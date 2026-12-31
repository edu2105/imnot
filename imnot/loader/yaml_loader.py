"""
YAML loader: reads and validates partner definition files.

Responsibilities:
- Scan the `partners/` directory for partner.yaml files.
- Parse each file into a structured PartnerDefinition dataclass/model.
- Validate required fields (partner name, base path, datapoints, patterns).
- Return a list of PartnerDefinition objects ready for consumption by the router.
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from imnot.engine.bodies import parse_payload
from imnot.engine.entities import Entity, parse_entities
from imnot.engine.matching import DEFAULT, describe, parse_match
from imnot.engine.rate_rules import RateRule, cost_problem, parse_rules
from imnot.engine.signing import signature_problem

logger = logging.getLogger(__name__)

SUPPORTED_PATTERNS = {"oauth", "polling", "callback", "static", "fetch", "paginated"}

_PAGINATION_VALID_KEYS = {
    "style",
    "items_field",
    "total_field",
    "has_more_field",
    "next_offset_field",
    "offset_echo_field",
    "limit_echo_field",
    "cursor_field",
    "cursor_ttl_seconds",
    "page_param",
    "size_param",
    "next_url_field",
    "previous_url_field",
    "total_pages",
}

_VALIDATE_VALID_KEYS = {"body", "query", "headers"}
_RULE_VALID_KEYS = {"required", "type", "allowed", "pattern", "min", "max"}
_VALID_RULE_TYPES = {"string", "integer", "number", "boolean", "array", "object"}

# Keys the loader and the pattern handlers actually read. Anything else is almost always a typo
# (``respose:``, ``vaildate:``) that would otherwise be ignored silently. Unknown keys are a
# warning when the server loads partners and an error in ``imnot validate`` / ``generate``.
_PARTNER_KEYS = {"partner", "description", "datapoints", "rate_limits", "entities"}
_DATAPOINT_KEYS = {"name", "description", "pattern", "endpoints", "pagination", "webhook"}
_WEBHOOK_KEYS = {"url", "method", "headers", "signature", "retries"}
_ENDPOINT_KEYS = {
    "method",
    "path",
    "step",
    "response",
    "validate",
    "rate_limit",
    "rate_limit_cost",
    "delay_ms",
    "fail",
    "match",
}
_FAIL_KEYS = {"status", "body", "headers", "first_n"}
MAX_DELAY_MS = 60_000
_RESPONSE_KEYS: dict[str, set[str]] = {
    "static": {"status", "body", "headers"},
    "oauth": {"status", "token_type", "expires_in"},
    "fetch": {"status", "headers", "payload_by"},
    "paginated": {"status"},
    "callback": {
        "status",
        "headers",
        "body",
        "callback_url_field",
        "callback_url_header",
        "callback_method",
        "callback_delay_seconds",
        "callback_headers",
        "callback_signature",
        "callback_retries",
    },
    "polling": {
        "status",
        "body",
        "headers",
        "generates_id",
        "id_header",
        "id_header_value",
        "id_body_field",
        "returns_payload",
        "pending",
    },
}
_PENDING_KEYS = {"times", "status", "body", "headers"}
_HTTP_METHODS = {"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"}

# imnot's own routes. A partner cannot declare a path here: its route would never answer (the
# built-in one is registered first) and removing the partner used to take the built-in route with it.
# The request journal and the metrics skip the same set (``engine/journal.py``).
RESERVED_PREFIXES = ("/imnot/", "/docs/")
RESERVED_EXACT = {"/imnot", "/healthz", "/docs", "/redoc", "/openapi.json"}


def is_reserved_path(path: str) -> bool:
    """True for imnot's own routes: ``/healthz``, ``/imnot/*``, ``/docs``, ``/redoc`` and ``/openapi.json``."""
    return path in RESERVED_EXACT or path.startswith(RESERVED_PREFIXES)


# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------


@dataclass
class EndpointDef:
    method: str  # HTTP verb, upper-cased
    path: str  # e.g. /staylink/reservations/{uuid}
    step: int | None  # polling step number (1/2/3); None for oauth/static/fetch
    response: dict[str, Any]  # raw response config from YAML
    validate: dict[str, Any] | None = None  # raw validate block; None when absent
    rate_limit: dict[str, Any] | list | None = None  # raw rate_limit block; None when absent
    delay_ms: int | None = None  # added latency before every response (see engine/faults.py)
    fail: dict[str, Any] | None = None  # simulated failure block; None when absent
    rate_limit_cost: int | str = 1  # weight in rules with unit: cost; or where to read it (query.limit)
    match: dict[str, list[str] | None] | None = None  # which requests it answers, see engine/matching.py
    variant: str | None = None  # set when it shares its method and path with others: `match` as text

    @property
    def route(self) -> str:
        """The path, and which requests it answers when that is not all of them. Unique for a method."""
        return self.path if self.variant is None else f"{self.path} when {self.variant}"


@dataclass
class DatapointDef:
    name: str  # e.g. "reservation"
    description: str
    pattern: str  # "oauth" | "polling" | "fetch" | "static" | "callback" | "paginated"
    endpoints: list[EndpointDef]
    pagination: dict[str, Any] | None = None  # raw pagination block; None for non-paginated patterns
    webhook: dict[str, Any] | None = None  # callback only: a webhook fired from the admin API, with no submit


@dataclass
class PartnerDef:
    partner: str  # e.g. "staylink"
    description: str
    datapoints: list[DatapointDef]
    source_path: Path  # absolute path to the partner.yaml file
    warnings: list[str] = field(default_factory=list)  # unknown keys found while parsing (see _PARTNER_KEYS)
    # Global payloads seeded from partners/<partner>/payloads/<datapoint>.json or .xml, keyed by datapoint name.
    seed_payloads: dict[str, Any] = field(default_factory=dict)
    rate_limits: list[Any] | None = None  # raw rate_limits block: rules shared by every endpoint
    entities: dict[str, Entity] = field(default_factory=dict)  # generated data, see engine/entities.py


# Patterns whose responses come from an uploaded payload, so they get admin payload routes; oauth and
# static are fully defined by the YAML. Single source: router, cli and postman import it.
PAYLOAD_PATTERNS = {"fetch", "polling", "callback", "paginated"}


def payload_shape_error(dp: DatapointDef, payload: Any) -> str | None:
    """Why *payload* can never be served by *dp*'s routes, or None if its shape is fine.

    Shared by payload files (load time) and the admin upload endpoints (upload time).
    """
    if dp.pattern == "paginated" and not isinstance(payload, list):
        return (
            "a 'paginated' payload must be a JSON array of items; imnot builds the envelope "
            "(items_field, totals, next links) itself"
        )
    keyed_by = next((ep.response["payload_by"] for ep in dp.endpoints if ep.response.get("payload_by")), None)
    if keyed_by is not None and not isinstance(payload, dict):
        return f"this datapoint uses payload_by: {keyed_by}; the payload must be a JSON object keyed by it"
    return None


def load_payload_files(partner: PartnerDef, payloads_dir: Path) -> tuple[dict[str, Any], list[str]]:
    """Read ``<payloads_dir>/<datapoint>.json`` and ``.xml`` files for *partner*.

    Returns ``(payloads, problems)``. A file is skipped (and reported) when it is neither JSON nor XML,
    its name matches no datapoint, the datapoint does not use a payload, or a ``paginated``
    payload is not a JSON array.
    """
    payloads: dict[str, Any] = {}
    problems: list[str] = []
    if not payloads_dir.is_dir():
        return payloads, problems
    by_name = {dp.name: dp for dp in partner.datapoints}
    for path in sorted(payloads_dir.iterdir()):
        if path.suffix not in (".json", ".xml"):
            continue
        label = f"payloads/{path.name}"
        dp = by_name.get(path.stem)
        if dp is None:
            problems.append(f"{label}: no datapoint named '{path.stem}' in partner '{partner.partner}'")
            continue
        if dp.pattern not in PAYLOAD_PATTERNS:
            problems.append(f"{label}: datapoint '{dp.name}' uses pattern '{dp.pattern}', which takes no payload")
            continue
        try:
            payload = parse_payload(path.read_bytes())
        except ValueError as exc:
            problems.append(f"{label}: invalid {path.suffix[1:].upper()} ({exc})")
            continue
        if dp.name in payloads:
            problems.append(f"{label}: '{dp.name}' also has a payload in payloads/{dp.name}.json; keep one")
            continue
        shape_error = payload_shape_error(dp, payload)
        if shape_error is not None:
            problems.append(f"{label}: {shape_error}")
            continue
        payloads[dp.name] = payload
    return payloads, problems


# ---------------------------------------------------------------------------
# Parsing helpers
# ---------------------------------------------------------------------------


_ERROR_SPEC_KEYS = {"status", "body", "headers"}


def _validate_error_spec(spec: Any, where: str) -> None:
    """The optional partner-shaped ``error:`` block of validate:/rate_limit: (see engine/errors.py)."""
    if not isinstance(spec, dict) or set(spec) - _ERROR_SPEC_KEYS:
        raise ValueError(f"{where}: 'error' must be a mapping with keys {sorted(_ERROR_SPEC_KEYS)}")
    _validate_status_and_headers(spec, where, "error")


def _validate_status_and_headers(block: dict[str, Any], where: str, name: str) -> None:
    """Shared by fail: and error: blocks: a required HTTP status and optional headers mapping."""
    status = block.get("status")
    if isinstance(status, bool) or not isinstance(status, int) or not 100 <= status <= 599:
        raise ValueError(f"{where}: '{name}.status' is required and must be an HTTP status code (got {status!r})")
    if block.get("headers") is not None and not isinstance(block["headers"], dict):
        raise ValueError(f"{where}: '{name}.headers' must be a mapping")


def _validate_validate_block(validate: Any, path_hint: str) -> None:
    if not isinstance(validate, dict):
        raise ValueError(f"Endpoint {path_hint}: 'validate' must be a mapping (got {validate!r})")
    if "error" in validate:
        _validate_error_spec(validate["error"], f"Endpoint {path_hint} validate")
        validate = {k: v for k, v in validate.items() if k != "error"}
    unknown_top = set(validate.keys()) - _VALIDATE_VALID_KEYS
    if unknown_top:
        raise ValueError(
            f"Endpoint {path_hint}: unknown key(s) under 'validate:': {sorted(unknown_top)}. "
            f"Allowed: {sorted(_VALIDATE_VALID_KEYS)}"
        )
    for section in _VALIDATE_VALID_KEYS:
        section_rules = validate.get(section)
        if section_rules is None:
            continue
        if not isinstance(section_rules, dict):
            raise ValueError(
                f"Endpoint {path_hint}: 'validate.{section}' must be a mapping of field names to rule dicts"
            )
        for field_name, field_rules in section_rules.items():
            if not isinstance(field_rules, dict):
                raise ValueError(f"Endpoint {path_hint}: 'validate.{section}.{field_name}' must be a rule dict")
            unknown_rule_keys = set(field_rules.keys()) - _RULE_VALID_KEYS
            if unknown_rule_keys:
                raise ValueError(
                    f"Endpoint {path_hint}: unknown rule attribute(s) for '{section}.{field_name}': "
                    f"{sorted(unknown_rule_keys)}. Allowed: {sorted(_RULE_VALID_KEYS)}"
                )
            rule_type = field_rules.get("type")
            if rule_type is not None and rule_type not in _VALID_RULE_TYPES:
                raise ValueError(
                    f"Endpoint {path_hint}: unknown type '{rule_type}' for '{section}.{field_name}'. "
                    f"Allowed: {sorted(_VALID_RULE_TYPES)}"
                )


def _validate_rate_limits(raw: Any, where: str, scope: str) -> list[RateRule]:
    rules = parse_rules(raw, where, scope)
    for rule in rules:
        if rule.error is not None:
            _validate_error_spec(rule.error, f"{where} rate limit '{rule.name}'")
    return rules


def _validate_pending_block(pending: Any, response: dict[str, Any], path: str, where: str) -> None:
    if not isinstance(pending, dict):
        raise ValueError(f"{where}: 'response.pending' must be a mapping (got {pending!r})")
    unknown = set(pending) - _PENDING_KEYS
    if unknown:
        raise ValueError(f"{where}: unknown key(s) in 'pending:' {sorted(unknown)}. Allowed: {sorted(_PENDING_KEYS)}")
    times = pending.get("times")
    if isinstance(times, bool) or not isinstance(times, int) or times <= 0:
        raise ValueError(f"{where}: 'pending.times' is required and must be a positive integer (got {times!r})")
    status = pending.get("status", 202)
    if isinstance(status, bool) or not isinstance(status, int) or not 100 <= status <= 599:
        raise ValueError(f"{where}: 'pending.status' must be an HTTP status code (got {status!r})")
    if pending.get("headers") is not None and not isinstance(pending["headers"], dict):
        raise ValueError(f"{where}: 'pending.headers' must be a mapping")
    if response.get("generates_id"):
        raise ValueError(f"{where}: 'pending' cannot be used on the step that generates the id")
    if "{id}" not in path:
        raise ValueError(f"{where}: 'pending' needs '{{id}}' in the path, so each request is counted separately")


_RETRY_KEYS = {"attempts", "backoff_seconds"}


def _validate_delivery(headers: Any, signature: Any, retries: Any, where: str, prefix: str) -> None:
    """The settings an endpoint's ``callback_*`` fields and a datapoint's ``webhook:`` block share."""
    if headers is not None and not isinstance(headers, dict):
        raise ValueError(f"{where}: '{prefix}headers' must be a mapping of header name to value")
    if signature is not None and (problem := signature_problem(signature)):
        field_name, _, message = problem.partition(" ")
        raise ValueError(f"{where}: '{prefix}signature{field_name}' {message}")
    if retries is not None:
        if not isinstance(retries, dict) or set(retries) - _RETRY_KEYS:
            raise ValueError(f"{where}: '{prefix}retries' must be a mapping with keys {sorted(_RETRY_KEYS)}")
        attempts = retries.get("attempts", 1)
        if isinstance(attempts, bool) or not isinstance(attempts, int) or not 1 <= attempts <= 10:
            raise ValueError(f"{where}: '{prefix}retries.attempts' must be an integer from 1 to 10")
        backoff = retries.get("backoff_seconds", 1)
        if isinstance(backoff, bool) or not isinstance(backoff, (int, float)) or not 0 <= backoff <= 60:
            raise ValueError(f"{where}: '{prefix}retries.backoff_seconds' must be a number from 0 to 60")


def _validate_webhook_block(webhook: Any, where: str) -> None:
    if not isinstance(webhook, dict) or set(webhook) - _WEBHOOK_KEYS:
        raise ValueError(f"{where}: 'webhook' must be a mapping with keys {sorted(_WEBHOOK_KEYS)} (got {webhook!r})")
    url = webhook.get("url")
    if url is not None and (not isinstance(url, str) or not url.startswith(("http://", "https://"))):
        raise ValueError(f"{where}: 'webhook.url' must be an http or https URL (got {url!r})")
    method = webhook.get("method", "POST")
    if not isinstance(method, str) or method.upper() not in _HTTP_METHODS:
        raise ValueError(f"{where}: 'webhook.method' must be one of {sorted(_HTTP_METHODS)} (got {method!r})")
    _validate_delivery(webhook.get("headers"), webhook.get("signature"), webhook.get("retries"), where, "webhook.")


def _validate_callback_delivery(response: dict[str, Any], where: str) -> None:
    # Same conversion as the handler (push.py), so everything that worked before still loads ("5" too).
    delay = response.get("callback_delay_seconds", 0)
    try:
        delay_ok = math.isfinite(float(delay))
    except (TypeError, ValueError):
        delay_ok = False
    if not delay_ok:
        raise ValueError(f"{where}: 'callback_delay_seconds' must be a number of seconds (got {delay!r})")
    _validate_delivery(
        response.get("callback_headers"),
        response.get("callback_signature"),
        response.get("callback_retries"),
        where,
        "callback_",
    )


def _validate_fail_block(fail: Any, where: str) -> None:
    if not isinstance(fail, dict):
        raise ValueError(f"{where}: 'fail' must be a mapping (got {fail!r})")
    unknown = set(fail) - _FAIL_KEYS
    if unknown:
        raise ValueError(f"{where}: unknown key(s) in 'fail:' {sorted(unknown)}. Allowed: {sorted(_FAIL_KEYS)}")
    _validate_status_and_headers(fail, where, "fail")
    first_n = fail.get("first_n")
    if first_n is not None and (isinstance(first_n, bool) or not isinstance(first_n, int) or first_n <= 0):
        raise ValueError(f"{where}: 'fail.first_n' must be a positive integer (got {first_n!r})")


def _check_unknown_keys(raw: dict[str, Any], known: set[str], where: str, warns: list[str] | None) -> None:
    if warns is None:
        return
    for key in sorted(set(raw) - known, key=str):
        warns.append(f"{where}: unknown key '{key}'. Known keys: {sorted(known)}")


def _parse_endpoint(
    raw: dict[str, Any],
    pattern: str,
    warns: list[str] | None = None,
) -> EndpointDef:
    if not isinstance(raw, dict):
        raise ValueError(f"Endpoint must be a mapping, got {raw!r}")
    method = raw.get("method")
    path = raw.get("path")

    if not method:
        raise ValueError(f"Endpoint is missing 'method': {raw}")
    if not path:
        raise ValueError(f"Endpoint is missing 'path': {raw}")
    if not isinstance(method, str) or method.upper() not in _HTTP_METHODS:
        raise ValueError(f"Endpoint {path}: 'method' must be one of {sorted(_HTTP_METHODS)} (got {method!r})")
    if not isinstance(path, str) or not path.startswith("/"):
        raise ValueError(f"Endpoint {method.upper()} {path}: 'path' must start with '/' (got {path!r})")
    where = f"Endpoint {method.upper()} {path}"
    if is_reserved_path(path.rstrip("/") or "/"):
        raise ValueError(
            f"{where}: this path belongs to imnot itself. /healthz, /imnot/*, /docs, /redoc and "
            "/openapi.json are reserved, use another path"
        )
    _check_unknown_keys(raw, _ENDPOINT_KEYS, where, warns)

    response = raw.get("response") or {}
    if not isinstance(response, dict):
        raise ValueError(f"{where}: 'response' must be a mapping (got {response!r})")
    status = response.get("status")
    if status is not None and (isinstance(status, bool) or not isinstance(status, int) or not 100 <= status <= 599):
        raise ValueError(f"{where}: 'response.status' must be an HTTP status code between 100 and 599 (got {status!r})")
    _check_unknown_keys(response, _RESPONSE_KEYS[pattern], f"{where} response", warns)
    if pattern in ("fetch", "callback") and not isinstance(response.get("headers"), dict | None):
        raise ValueError(f"{where}: 'response.headers' must be a mapping")
    if pattern == "callback":
        _validate_callback_delivery(response, where)
        has_field, has_header = bool(response.get("callback_url_field")), bool(response.get("callback_url_header"))
        if has_field == has_header:
            raise ValueError(
                f"{where}: callback needs exactly one of "
                "'response.callback_url_field' or 'response.callback_url_header'"
            )
    payload_by = response.get("payload_by")
    if pattern == "fetch" and payload_by is not None:
        if not isinstance(payload_by, str) or f"{{{payload_by}}}" not in path:
            raise ValueError(
                f"{where}: 'response.payload_by' must name a path parameter, "
                f"e.g. 'id' for '{{id}}' (got {payload_by!r})"
            )
    if pattern == "polling" and response.get("pending") is not None:
        _validate_pending_block(response["pending"], response, path, where)
    if pattern == "polling" and response.get("generates_id"):
        if not (response.get("id_header") and response.get("id_header_value")) and not response.get("id_body_field"):
            raise ValueError(f"{where}: 'generates_id: true' needs 'id_header' + 'id_header_value' or 'id_body_field'")

    step = raw.get("step")
    if pattern == "polling" and (step is None or isinstance(step, (dict, list))):
        raise ValueError(f"{where}: a polling endpoint needs a 'step' number (got {step!r})")

    raw_validate = raw.get("validate")
    if raw_validate is not None:
        _validate_validate_block(raw_validate, f"{method.upper()} {path}")

    delay_ms = raw.get("delay_ms")
    if delay_ms is not None and (
        isinstance(delay_ms, bool) or not isinstance(delay_ms, int) or not 0 <= delay_ms <= MAX_DELAY_MS
    ):
        raise ValueError(f"{where}: 'delay_ms' must be an integer between 0 and {MAX_DELAY_MS} (got {delay_ms!r})")
    fail = raw.get("fail")
    if fail is not None:
        _validate_fail_block(fail, where)

    raw_rate_limit = raw.get("rate_limit")
    if raw_rate_limit is not None:
        _validate_rate_limits(raw_rate_limit, where, f"{method.upper()} {path}")
    match = raw.get("match")
    if match is not None:
        try:
            match = parse_match(match)
        except ValueError as exc:
            raise ValueError(f"{where}: {exc}") from None
    cost = raw.get("rate_limit_cost", 1)
    if cost_problem(cost):
        raise ValueError(
            f"{where}: 'rate_limit_cost' must be a whole number, or where to read it: query.<name>, headers.<name>, "
            f"path.<name> or body.<field> (got {cost!r})"
        )

    return EndpointDef(
        method=method.upper(),
        path=path.rstrip("/") or "/",
        step=step,  # only polling endpoints carry this
        response=response,
        validate=raw_validate,
        rate_limit=raw_rate_limit,
        delay_ms=delay_ms,
        fail=fail,
        rate_limit_cost=cost,
        match=match,
    )


def _parse_datapoint(raw: dict[str, Any], partner: str, warns: list[str] | None = None) -> DatapointDef:
    if not isinstance(raw, dict):
        raise ValueError(f"Datapoint in partner '{partner}' must be a mapping, got {raw!r}")
    name = raw.get("name")
    pattern = raw.get("pattern")

    if not name:
        raise ValueError(f"Datapoint in partner '{partner}' is missing 'name'")
    if not pattern:
        raise ValueError(f"Datapoint '{name}' in partner '{partner}' is missing 'pattern'")
    if pattern not in SUPPORTED_PATTERNS:
        raise ValueError(
            f"Datapoint '{name}' in partner '{partner}' uses unknown pattern '{pattern}'. "
            f"Supported: {sorted(SUPPORTED_PATTERNS)}"
        )

    webhook = raw.get("webhook")
    if webhook is not None:
        where = f"Datapoint '{name}' in partner '{partner}'"
        if pattern != "callback":
            raise ValueError(f"{where}: 'webhook:' is only supported by the 'callback' pattern (got '{pattern}')")
        _validate_webhook_block(webhook, where)

    raw_endpoints = raw.get("endpoints")
    if not raw_endpoints and webhook is not None:
        raw_endpoints = []  # a webhook the partner sends on its own: there is nothing to submit
    elif not raw_endpoints:
        hint = " (a callback with no submit needs a 'webhook:' block)" if pattern == "callback" else ""
        raise ValueError(f"Datapoint '{name}' in partner '{partner}' has no endpoints{hint}")
    if not isinstance(raw_endpoints, list):
        raise ValueError(f"Datapoint '{name}' in partner '{partner}': 'endpoints' must be a list")
    _check_unknown_keys(raw, _DATAPOINT_KEYS, f"Datapoint '{name}' in partner '{partner}'", warns)

    pagination: dict[str, Any] | None = None
    if pattern == "paginated":
        raw_pagination = raw.get("pagination")
        if not raw_pagination:
            raise ValueError(
                f"Datapoint '{name}' in partner '{partner}' with pattern 'paginated' requires a 'pagination:' block"
            )
        if not isinstance(raw_pagination, dict):
            raise ValueError(
                f"Datapoint '{name}' in partner '{partner}': 'pagination' must be a mapping (got {raw_pagination!r})"
            )
        unknown_keys = set(raw_pagination.keys()) - _PAGINATION_VALID_KEYS
        if unknown_keys:
            raise ValueError(
                f"Datapoint '{name}' in partner '{partner}': unrecognized key(s) in "
                f"'pagination:' block: {sorted(unknown_keys)}. "
                f"Recognized keys: {sorted(_PAGINATION_VALID_KEYS)}"
            )
        style = raw_pagination.get("style")
        if not style:
            raise ValueError(f"Datapoint '{name}' in partner '{partner}': 'pagination.style' is required")
        _VALID_STYLES = {"offset_limit", "cursor", "page_number", "page_number_url"}
        if style not in _VALID_STYLES:
            raise ValueError(
                f"Datapoint '{name}' in partner '{partner}': 'pagination.style' must be one of "
                f"{sorted(_VALID_STYLES)} (got '{style}')"
            )
        if not raw_pagination.get("items_field"):
            raise ValueError(f"Datapoint '{name}' in partner '{partner}': 'pagination.items_field' is required")
        if style == "cursor" and not raw_pagination.get("cursor_field"):
            raise ValueError(
                f"Datapoint '{name}' in partner '{partner}': 'pagination.cursor_field' is required for style 'cursor'"
            )
        if style == "page_number_url" and (
            not raw_pagination.get("next_url_field") or not raw_pagination.get("previous_url_field")
        ):
            raise ValueError(
                f"Datapoint '{name}' in partner '{partner}': 'pagination.next_url_field' and "
                f"'pagination.previous_url_field' are both required for style 'page_number_url'"
            )
        if "total_pages" in raw_pagination:
            total_pages = raw_pagination["total_pages"]
            if isinstance(total_pages, bool) or not isinstance(total_pages, int) or total_pages <= 0:
                raise ValueError(
                    f"Datapoint '{name}' in partner '{partner}': 'pagination.total_pages' must be a "
                    f"positive integer (got {total_pages!r})"
                )
        if "cursor_ttl_seconds" in raw_pagination:
            ttl = raw_pagination["cursor_ttl_seconds"]
            try:
                int(ttl)  # same conversion as the handler (paginated.py): "3600" keeps working
            except (TypeError, ValueError, OverflowError):
                raise ValueError(
                    f"Datapoint '{name}' in partner '{partner}': 'pagination.cursor_ttl_seconds' must be a "
                    f"number of seconds, 0 for cursors that never expire (got {ttl!r})"
                ) from None
        pagination = raw_pagination

    endpoints = [_parse_endpoint(e, pattern, warns) for e in raw_endpoints]
    if pattern == "polling":
        steps = [ep.step for ep in endpoints]
        repeated = sorted({s for s in steps if steps.count(s) > 1}, key=str)
        if repeated:
            raise ValueError(
                f"Datapoint '{name}' in partner '{partner}': step number(s) {repeated} are used by more than "
                "one endpoint; every polling endpoint needs its own 'step'"
            )

    return DatapointDef(
        name=name,
        description=raw.get("description", ""),
        pattern=pattern,
        endpoints=endpoints,
        pagination=pagination,
        webhook=webhook,
    )


def _name_variants(endpoints: list[EndpointDef], partner: str) -> None:
    """Set ``variant`` in the endpoints whose method and path are shared through ``match:``."""
    shared = {(ep.method, ep.path) for ep in endpoints if ep.match}
    seen: set[tuple[str, str]] = set()
    for ep in endpoints:
        if (ep.method, ep.path) not in shared:
            continue
        ep.variant = describe(ep.match) if ep.match else DEFAULT
        if (ep.method, ep.route) in seen:
            raise ValueError(
                f"Partner '{partner}': two endpoints answer {ep.method} {ep.route}. Only one can have the same "
                "'match', and only one can have none"
            )
        seen.add((ep.method, ep.route))


def _parse_partner(raw: Any, source_path: Path, strict: bool = False) -> PartnerDef:
    if not isinstance(raw, dict):
        raise ValueError(f"Partner YAML at {source_path} must be a YAML mapping with a 'partner' key")
    partner = raw.get("partner")
    if not partner:
        raise ValueError(f"Partner YAML at {source_path} is missing the 'partner' key")

    raw_datapoints = raw.get("datapoints")
    if not raw_datapoints:
        raise ValueError(f"Partner '{partner}' has no datapoints defined")
    if not isinstance(raw_datapoints, list):
        raise ValueError(f"Partner '{partner}': 'datapoints' must be a list")

    warns: list[str] = []
    _check_unknown_keys(raw, _PARTNER_KEYS, f"Partner '{partner}'", warns)
    datapoints = [_parse_datapoint(dp, partner, warns) for dp in raw_datapoints]
    _name_variants([ep for dp in datapoints for ep in dp.endpoints], partner)
    rate_limits = raw.get("rate_limits")
    if rate_limits is not None:
        endpoints = {f"{ep.method} {ep.path}" for dp in datapoints for ep in dp.endpoints}
        for rule in _validate_rate_limits(rate_limits, f"Partner '{partner}'", "partner"):
            missing = sorted(set(rule.only) - endpoints)
            if missing:
                raise ValueError(f"Partner '{partner}': rate limit '{rule.name}': 'only' names no endpoint: {missing}")
    entities: dict[str, Entity] = {}
    if raw.get("entities") is not None:
        takes_payload = {dp.name: dp.pattern == "paginated" for dp in datapoints if dp.pattern in PAYLOAD_PATTERNS}
        entities = parse_entities(raw["entities"], f"Partner '{partner}'", takes_payload)
    if strict and warns:
        raise ValueError("; ".join(warns))

    return PartnerDef(
        partner=partner,
        description=raw.get("description", ""),
        datapoints=datapoints,
        source_path=source_path,
        warnings=warns,
        rate_limits=rate_limits,
        entities=entities,
    )


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def parse_partner_yaml(text: str, source_path: Path = Path("<input>"), strict: bool = False) -> PartnerDef:
    """Parse and validate a partner YAML string.

    With ``strict=True`` unknown keys are errors instead of entries in ``PartnerDef.warnings``.

    Raises:
        yaml.YAMLError: if the text is not valid YAML.
        ValueError: if the parsed content fails schema validation.
    """
    raw = yaml.safe_load(text)
    try:
        return _parse_partner(raw, source_path, strict=strict)
    except ValueError:
        raise
    except Exception as exc:
        # A shape no check above expected (a list where a mapping goes…): still a validation error for
        # the caller, never a crash of `imnot validate` or a 500 of POST /imnot/admin/partners.
        raise ValueError(f"Partner YAML at {source_path} has an unexpected structure ({exc!r})") from exc


def load_partners(partners_dir: Path) -> list[PartnerDef]:
    """Scan *partners_dir* for partner.yaml files and return parsed definitions.

    Each subdirectory of *partners_dir* may contain a ``partner.yaml`` file.
    Files that fail to parse are logged and skipped so a single bad definition
    does not prevent the rest from loading.
    """
    if not partners_dir.is_dir():
        raise FileNotFoundError(f"Partners directory not found: {partners_dir}")

    yaml_files = sorted(partners_dir.glob("*/partner.yaml"))
    if not yaml_files:
        logger.warning("No partner.yaml files found in %s", partners_dir)
        return []

    partners: list[PartnerDef] = []
    for yaml_path in yaml_files:
        try:
            partner = parse_partner_yaml(yaml_path.read_text(), yaml_path)
            for warning in partner.warnings:
                logger.warning("%s: %s (ignored)", yaml_path, warning)
            partner.seed_payloads, problems = load_payload_files(partner, yaml_path.parent / "payloads")
            for problem in problems:
                logger.warning("%s: %s (skipped)", yaml_path.parent, problem)
            partners.append(partner)
            logger.info(
                "Loaded partner '%s' with %d datapoint(s) from %s",
                partner.partner,
                len(partner.datapoints),
                yaml_path,
            )
        except Exception as exc:  # whatever is wrong with one partner, the others still load
            logger.error("Failed to load partner from %s: %s", yaml_path, exc)

    return partners
