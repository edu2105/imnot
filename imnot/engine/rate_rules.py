"""
Rate limit rules: what ``rate_limit:`` (an endpoint) and ``rate_limits:`` (a whole partner) may say.

``parse_rules`` turns the YAML into ``RateRule`` objects and is also the validation the loader runs. The
counting lives in ``rate_limiter.py``. This module imports nothing from the loader, which imports it.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Any

ALGORITHMS = {"sliding_window", "sliding_counter", "fixed_window", "token_bucket", "leaky_bucket", "concurrency"}
HEADER_STYLES = {"x-ratelimit", "x-ratelimit-seconds", "ratelimit", "ratelimit-structured"}
RETRY_AFTER_FORMATS = {"seconds", "http-date", "none"}
MAX_QUEUE_SECONDS = 60

_UNITS = {"ms": 0.001, "s": 1, "m": 60, "h": 3600, "d": 86400}
_UNIT_NAMES = {1: "second", 60: "minute", 3600: "hour", 86400: "day"}
_DURATION = re.compile(r"(\d+(?:\.\d+)?)\s*(ms|s|m|h|d)")
_BY = re.compile(r"credential|endpoint|ip|(?:headers|query|path)\.[^\s{}.]+|body(?:\.[^\s{}.]+)+")
_COST = re.compile(r"(?:headers|query|path)\.[^\s{}.]+|body(?:\.[^\s{}.]+)+")

_SHORTHAND = "requests_per_minute"
_KEYS = {
    "name",
    "algorithm",
    "limit",
    "per",
    "burst",
    "window",
    "by",
    "unit",
    "count_rejected",
    "block_for",
    "enforce",
    "headers",
    "retry_after",
    "error",
}
_PARTNER_KEYS = _KEYS | {"only"}


@dataclass(frozen=True)
class RateRule:
    scope: str  # "partner", or "METHOD /path" for a rule declared on one endpoint
    name: str
    algorithm: str
    limit: int
    per: float  # seconds; 0 for concurrency
    burst: int  # token_bucket: capacity; leaky_bucket: requests that may wait
    window: str = "clock"  # fixed_window: starts on the clock (UTC) or at the first_request
    by: tuple[str, ...] = ()
    unit: str = "requests"  # or "cost": each request weighs its endpoint's rate_limit_cost
    count_rejected: bool = False
    block_for: float = 0
    enforce: bool = True
    headers: str | dict[str, Any] | None = None
    retry_after: str = "seconds"
    error: dict[str, Any] | None = None
    only: tuple[str, ...] = ()  # partner rules: the "METHOD /path" they apply to (empty = all)

    @property
    def capacity(self) -> int:
        """The most that can go through at once: what the report compares the peak with."""
        if self.algorithm == "token_bucket":
            return self.burst
        if self.algorithm == "leaky_bucket":
            return self.burst + 1
        return self.limit

    @property
    def text(self) -> str:
        what = "requests" if self.unit == "requests" else "units"
        if self.algorithm == "concurrency":
            return f"{self.limit} concurrent {what}"
        return f"{self.limit} {what} per {_UNIT_NAMES.get(int(self.per), '') or f'{self.per:g} seconds'}"


def parse_duration(value: Any) -> float | None:
    """Seconds in ``30``, ``"500ms"``, ``"10s"``, ``"1m"``, ``"1h"`` or ``"1d"``; None if it is none of them."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        seconds = float(value)
    else:
        match = _DURATION.fullmatch(value.strip()) if isinstance(value, str) else None
        if match is None:
            return None
        seconds = float(match.group(1)) * _UNITS[match.group(2)]
    return seconds if math.isfinite(seconds) and seconds > 0 else None


def _positive_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def parse_rules(raw: Any, where: str, scope: str) -> list[RateRule]:
    """The rules of one ``rate_limit:`` (a mapping, or a list) or ``rate_limits:`` (a list). Raises ValueError."""
    key = "rate_limits" if scope == "partner" else "rate_limit"
    if scope == "partner" and not isinstance(raw, list):
        raise ValueError(f"{where}: 'rate_limits' must be a list of rules (got {raw!r})")
    if isinstance(raw, list) and not raw:
        raise ValueError(f"{where}: '{key}' must have at least one rule")
    items = raw if isinstance(raw, list) else [raw]
    if not all(isinstance(item, dict) for item in items):
        raise ValueError(f"{where}: '{key}' must be a mapping{'' if scope == 'partner' else ' or a list of them'}")
    rules = [_parse_rule(item, f"{where}: '{key}'", scope) for item in items]
    names = [rule.name for rule in rules]
    for name in names:
        if names.count(name) > 1:
            raise ValueError(f"{where}: '{key}' has more than one rule named '{name}'; give each its own 'name'")
    return rules


def _parse_rule(raw: dict[str, Any], where: str, scope: str) -> RateRule:
    known = _PARTNER_KEYS if scope == "partner" else _KEYS
    if _SHORTHAND in raw:
        unknown = set(raw) - {_SHORTHAND, "error"}
        if unknown:
            raise ValueError(
                f"{where}: unknown key(s) {sorted(unknown, key=str)} next to '{_SHORTHAND}', which only takes 'error'. "
                "For anything else use 'limit' and 'per'"
            )
        if not _positive_int(raw[_SHORTHAND]):
            raise ValueError(f"{where}: '{_SHORTHAND}' must be a positive integer (got {raw[_SHORTHAND]!r})")
        raw = {"algorithm": "token_bucket", "limit": raw[_SHORTHAND], "per": 60, "error": raw.get("error")}
    unknown = set(raw) - known
    if unknown:
        raise ValueError(
            f"{where}: unknown key(s) {sorted(unknown, key=str)}. Allowed: {sorted(known)}, or '{_SHORTHAND}' alone"
        )
    algorithm = raw.get("algorithm", "sliding_window")
    if algorithm not in list(ALGORITHMS):
        raise ValueError(f"{where}: 'algorithm' must be one of {sorted(ALGORITHMS)} (got {algorithm!r})")
    if not _positive_int(raw.get("limit")):
        raise ValueError(
            f"{where}: 'limit' must be a positive integer, or use '{_SHORTHAND}' (got {raw.get('limit')!r})"
        )
    limit = raw["limit"]

    per = 0.0
    if algorithm == "concurrency":
        if "per" in raw:
            raise ValueError(f"{where}: 'per' does not apply to 'concurrency': it counts requests in progress")
    else:
        parsed = parse_duration(raw.get("per"))
        if parsed is None:
            raise ValueError(f"{where}: 'per' must be a duration like 1s, 30s, 1m, 1h or 1d (got {raw.get('per')!r})")
        per = parsed

    burst = raw.get("burst", {"token_bucket": limit, "leaky_bucket": 0}.get(algorithm, 0))
    if "burst" in raw and algorithm not in ("token_bucket", "leaky_bucket"):
        raise ValueError(f"{where}: 'burst' only applies to token_bucket and leaky_bucket")
    if isinstance(burst, bool) or not isinstance(burst, int) or burst < (1 if algorithm == "token_bucket" else 0):
        raise ValueError(f"{where}: 'burst' must be a positive integer (got {burst!r})")
    if algorithm == "leaky_bucket" and burst * per / limit > MAX_QUEUE_SECONDS:
        raise ValueError(f"{where}: with this 'burst' a request could wait more than {MAX_QUEUE_SECONDS} seconds")
    window = raw.get("window", "clock")
    if window not in ("clock", "first_request") or ("window" in raw and algorithm != "fixed_window"):
        raise ValueError(f"{where}: 'window' is 'clock' or 'first_request', and only for fixed_window (got {window!r})")

    by = raw.get("by", [])
    by = [by] if isinstance(by, str) else by
    if not isinstance(by, list) or not all(isinstance(b, str) and _BY.fullmatch(b) for b in by):
        raise ValueError(
            f"{where}: 'by' takes credential, endpoint, ip, headers.<name>, query.<name>, path.<name> or "
            f"body.<field>, one or a list (got {by!r})"
        )
    unit = raw.get("unit", "requests")
    if unit not in ("requests", "cost"):
        raise ValueError(f"{where}: 'unit' must be 'requests' or 'cost' (got {unit!r})")
    for flag in ("count_rejected", "enforce"):
        if not isinstance(raw.get(flag, True), bool):
            raise ValueError(f"{where}: '{flag}' must be true or false (got {raw[flag]!r})")
    count_rejected = raw.get("count_rejected", False)
    if count_rejected and algorithm in ("concurrency", "leaky_bucket"):
        raise ValueError(f"{where}: 'count_rejected' does not apply to {algorithm}")
    block_for = 0.0
    if raw.get("block_for") is not None:
        parsed = parse_duration(raw["block_for"])
        if parsed is None:
            raise ValueError(f"{where}: 'block_for' must be a duration like 30s or 5m (got {raw['block_for']!r})")
        block_for = parsed

    headers = raw.get("headers")
    if headers is not None and not isinstance(headers, dict) and headers not in list(HEADER_STYLES):
        raise ValueError(
            f"{where}: 'headers' must be one of {sorted(HEADER_STYLES)} or a mapping of header name to value "
            f"(got {headers!r})"
        )
    retry_after = raw.get("retry_after", "seconds")
    if retry_after not in list(RETRY_AFTER_FORMATS):
        raise ValueError(f"{where}: 'retry_after' must be one of {sorted(RETRY_AFTER_FORMATS)} (got {retry_after!r})")
    only = raw.get("only", [])
    only = [only] if isinstance(only, str) else only
    if not isinstance(only, list) or not all(isinstance(o, str) and len(o.split()) == 2 for o in only):
        raise ValueError(f"{where}: 'only' takes endpoints as 'GET /path', one or a list (got {only!r})")
    only = [f"{method.upper()} {path.rstrip('/') or '/'}" for method, path in (o.split() for o in only)]

    name = raw.get("name")
    if name is not None and (not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9._-]{1,64}", name)):
        raise ValueError(f"{where}: 'name' must be up to 64 letters, digits, '.', '_' or '-' (got {name!r})")
    if name is None:
        per_text = "concurrent" if algorithm == "concurrency" else f"{per:g}s"
        name = "-".join([str(limit), per_text, *(re.sub(r"[^A-Za-z0-9._-]", "_", b) for b in by)])
    return RateRule(
        scope=scope,
        name=name,
        algorithm=algorithm,
        limit=limit,
        per=per,
        burst=burst,
        window=window,
        by=tuple(by),
        unit=unit,
        count_rejected=count_rejected,
        block_for=block_for,
        enforce=raw.get("enforce", True),
        headers=headers,
        retry_after=retry_after,
        error=raw.get("error"),
        only=tuple(only),
    )


def cost_problem(cost: Any) -> bool:
    """True when *cost* is not a valid ``rate_limit_cost``: a whole number, or where to read one in the request."""
    if isinstance(cost, str):
        return _COST.fullmatch(cost) is None
    return isinstance(cost, bool) or not isinstance(cost, int) or cost < 0
