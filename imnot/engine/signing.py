"""
Webhook signatures: how the senders of real webhooks sign them.

``callback_signature`` / ``webhook.signature`` is ``{secret, …}`` plus either a ``scheme`` (one of
``SCHEMES``, named after the service or spec it copies) or the individual fields, which also override
the scheme's:

    header            — header that carries the signature
    algorithm         — sha256 (default), sha512, sha1
    signed            — what is signed; {body}, {timestamp} and {id} are replaced (default: {body})
    format            — the header value; {signature}, {algorithm}, {timestamp} and {id} are replaced
    encoding          — of the digest: hex (default) or base64
    secret_encoding   — text (default), or base64 for a key given as base64, with or without "whsec_"
    timestamp_header  — also send the timestamp (Unix seconds) in this header
    id_header         — also send the event id in this header

Knows nothing about HTTP or the loader; the loader calls ``signature_problem`` to validate.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import re
from typing import Any

DEFAULT_SIGNATURE_HEADER = "X-Imnot-Signature"
ALGORITHMS = {"sha256": hashlib.sha256, "sha512": hashlib.sha512, "sha1": hashlib.sha1}

_DEFAULTS = {
    "header": DEFAULT_SIGNATURE_HEADER,
    "algorithm": "sha256",
    "signed": "{body}",
    "format": "{algorithm}={signature}",
    "encoding": "hex",
    "secret_encoding": "text",  # nosec B105: the name of an encoding, not a password
}
SCHEMES: dict[str, dict[str, str]] = {
    "github": {"header": "X-Hub-Signature-256"},
    "shopify": {"header": "X-Shopify-Hmac-Sha256", "format": "{signature}", "encoding": "base64"},
    "slack": {
        "header": "X-Slack-Signature",
        "signed": "v0:{timestamp}:{body}",
        "format": "v0={signature}",
        "timestamp_header": "X-Slack-Request-Timestamp",
    },
    "standard-webhooks": {  # https://www.standardwebhooks.com: Svix and the services built on it
        "header": "webhook-signature",
        "signed": "{id}.{timestamp}.{body}",
        "format": "v1,{signature}",
        "encoding": "base64",
        "secret_encoding": "base64",  # nosec B105: the name of an encoding, not a password
        "timestamp_header": "webhook-timestamp",
        "id_header": "webhook-id",
    },
    "stripe": {
        "header": "Stripe-Signature",
        "signed": "{timestamp}.{body}",
        "format": "t={timestamp},v1={signature}",
    },
}
KEYS = {"secret", "scheme", "timestamp_header", "id_header", *_DEFAULTS}
_FIELD = re.compile(r"\{(\w+)\}")
_ALLOWED_FIELDS = {
    "signed": {"body", "timestamp", "id"},
    "format": {"signature", "algorithm", "timestamp", "id"},
}
_REQUIRED_FIELD = {"signed": "body", "format": "signature"}


def _resolved(config: dict[str, Any]) -> dict[str, Any]:
    return {**_DEFAULTS, **SCHEMES.get(config.get("scheme", ""), {}), **config}


def _key(secret: str, encoding: str) -> bytes:
    if encoding == "base64":
        return base64.b64decode(secret.removeprefix("whsec_"), validate=True)
    return secret.encode()


def signature_problem(config: Any) -> str | None:
    """Why *config* is not a valid signature block, starting with the offending field; None when it is fine."""
    if not isinstance(config, dict) or set(config) - KEYS:
        return f" must be a mapping with keys {sorted(KEYS)}"
    if not config.get("secret") or not isinstance(config["secret"], str):
        return ".secret is required (a string)"
    if "scheme" in config and config["scheme"] not in list(SCHEMES):
        return f".scheme must be one of {sorted(SCHEMES)} (got {config['scheme']!r})"
    for key, value in config.items():
        if not isinstance(value, str) or not value:
            return f".{key} must be a non-empty string (got {value!r})"
    cfg = _resolved(config)
    for key, allowed in (
        ("algorithm", sorted(ALGORITHMS)),
        ("encoding", ["base64", "hex"]),
        ("secret_encoding", ["base64", "text"]),
    ):
        if cfg[key] not in allowed:
            return f".{key} must be one of {allowed} (got {cfg[key]!r})"
    for key, allowed_fields in _ALLOWED_FIELDS.items():
        used = set(_FIELD.findall(cfg[key]))
        if used - allowed_fields:
            known = ", ".join("{" + field + "}" for field in sorted(allowed_fields))
            return f".{key} only knows {known} (got {cfg[key]!r})"
        if _REQUIRED_FIELD[key] not in used:
            return f".{key} must contain {{{_REQUIRED_FIELD[key]}}} (got {cfg[key]!r})"
    try:
        _key(cfg["secret"], cfg["secret_encoding"])
    except ValueError:
        return ".secret must be base64 (optionally after 'whsec_') when secret_encoding is base64"
    return None


def signature_headers(config: dict[str, Any], body: bytes, event_id: str, timestamp: int) -> dict[str, str]:
    """The headers that sign *body*: the signature, plus the id and timestamp ones when configured."""
    cfg = _resolved(config)
    fields = {"timestamp": str(timestamp), "id": event_id, "algorithm": cfg["algorithm"]}
    # Around the body, not through it: the body is bytes and may itself contain "{id}".
    signed = b"".join(
        body if part == "{body}" else _fill(part, fields).encode() for part in re.split(r"(\{body\})", cfg["signed"])
    )
    digest = hmac.new(_key(cfg["secret"], cfg["secret_encoding"]), signed, ALGORITHMS[cfg["algorithm"]]).digest()
    fields["signature"] = base64.b64encode(digest).decode() if cfg["encoding"] == "base64" else digest.hex()
    headers = {cfg["header"]: _fill(cfg["format"], fields)}
    if cfg.get("timestamp_header"):
        headers[cfg["timestamp_header"]] = fields["timestamp"]
    if cfg.get("id_header"):
        headers[cfg["id_header"]] = event_id
    return headers


def _fill(template: str, fields: dict[str, str]) -> str:
    return _FIELD.sub(lambda m: fields[m.group(1)], template)
