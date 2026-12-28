"""
Request journal: records what consumers send to the mock routes.

A pure ASGI middleware (not BaseHTTPMiddleware): it reads the first ``MAX_BODY_BYTES`` of the request
body, replays them to the app and lets the app read the rest itself, so a large body is never held
here. The entry is written when the response ends, before its last chunk goes out: a test that asks
for the journal right after a response always finds it, also while a callback is still being delivered.
Entries are stored by ``SessionStore.log_request`` and served by ``GET /imnot/admin/requests``.

Not recorded: imnot's own routes (``/imnot/*``), ``/healthz`` and FastAPI's docs.
Requests that match no mock route are recorded with ``partner = None``: that is usually the
answer to "why is my integration getting 404s?".
"""

from __future__ import annotations

import logging
import re
from typing import Any

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from imnot.engine.bodies import is_xml
from imnot.loader.yaml_loader import is_reserved_path

logger = logging.getLogger(__name__)

MAX_BODY_BYTES = 64 * 1024
_SECRET_HEADERS = {"authorization", "proxy-authorization", "cookie", "x-api-key"}
_SECRET_PATTERN = r"token|secret|password|api[-_]?key"  # nosec B105: field names to redact, not a password
_SECRET_WORDS = re.compile(_SECRET_PATTERN, re.IGNORECASE)
REDACTED = "[redacted]"
# Values of secret-named fields, edited in the text so the rest of the body stays byte for byte as sent
# (and a truncated body is still covered): JSON string members and form/query pairs. Field names are
# bounded to 128 characters so a body like '{"tokentoken…' with no closing quote stays linear.
_SECRET_JSON_MEMBER = re.compile(
    rf'("[^"\\]{{0,128}}(?:{_SECRET_PATTERN})[^"\\]{{0,128}}"\s*:\s*)"(?:[^"\\]|\\.)*(?:"|$)', re.IGNORECASE
)
_SECRET_FORM_PAIR = re.compile(rf"((?:^|&)[^=&]{{0,128}}(?:{_SECRET_PATTERN})[^=&]{{0,128}}=)[^&]*", re.IGNORECASE)
# The same in XML: the text of an element (<wsse:Password Type="…">) and an attribute (MessagePassword="…").
# EchoToken only pairs a request with its answer, and people look for it in the journal.
_SECRET_XML_NAME = rf"[\w.:-]{{0,128}}(?:(?<!echo)(?:{_SECRET_PATTERN}))[\w.-]{{0,128}}"
_SECRET_XML_TEXT = re.compile(
    rf"(<{_SECRET_XML_NAME}(?:\s[^<>]{{0,1024}})?>\s*)(?:<!\[CDATA\[[\s\S]*?(?:\]\]>|$)|[^<\s])"
    r"(?:<!\[CDATA\[[\s\S]*?(?:\]\]>|$)|[^<])*",
    re.IGNORECASE,
)
_SECRET_XML_ATTRIBUTE = re.compile(rf"""(\s{_SECRET_XML_NAME}\s*=\s*)(?:"[^"]*(?:"|$)|'[^']*(?:'|$))""", re.IGNORECASE)


def is_secret_name(name: str) -> bool:
    """True for a header or field whose value is a credential, by its name."""
    return name.lower() in _SECRET_HEADERS or _SECRET_WORDS.search(name) is not None


def redact_headers(headers: list[tuple[bytes, bytes]]) -> dict[str, str]:
    out: dict[str, str] = {}
    for raw_name, raw_value in headers:
        name = raw_name.decode("latin-1").lower()
        value = raw_value.decode("latin-1")
        out[name] = REDACTED if is_secret_name(name) else value
    return out


def redact_query(query: str) -> str:
    return _SECRET_FORM_PAIR.sub(rf"\g<1>{REDACTED}", query)


def redact_body(body: str, content_type: str | None) -> str:
    """Replace the values of fields named like a secret (``client_secret``, ``password``, ``access_token``…)."""
    if is_xml(body):
        body = _SECRET_XML_TEXT.sub(rf"\g<1>{REDACTED}", body)
        return _SECRET_XML_ATTRIBUTE.sub(rf'\g<1>"{REDACTED}"', body)
    body = _SECRET_JSON_MEMBER.sub(rf'\g<1>"{REDACTED}"', body)
    if content_type and content_type.split(";")[0].strip().lower() == "application/x-www-form-urlencoded":
        body = redact_query(body)
    return body


def is_mock_path(path: str) -> bool:
    """True for requests to the mock routes (and unmatched paths), False for imnot's own routes and docs."""
    return not is_reserved_path(path)


def route_owner(scope: Scope) -> tuple[str | None, str | None]:
    """``(partner, datapoint)`` of the mock route that handled *scope*, or ``(None, None)``. Call after the app ran."""
    app: Any = scope.get("app")
    if (shared := scope.get("imnot.owner")) is not None:  # set by engine/matching.py
        return tuple(shared.split("/", 1))
    route_path: str | None = getattr(scope.get("route"), "path", None)
    if route_path is None or app is None:
        return None, None
    canonical = route_path[:-1] if route_path.endswith("/") and route_path != "/" else route_path
    owner = getattr(app.state, "registered_routes", {}).get((scope.get("method", ""), canonical))
    if not owner:
        return None, None
    partner, datapoint = owner.split("/", 1)
    return partner, datapoint


class JournalMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        path: str = scope.get("path", "")
        if scope["type"] != "http" or not is_mock_path(path):
            await self.app(scope, receive, send)
            return

        # Read the start of the body up front (handlers that ignore it, and unmatched routes, never
        # call receive), replay it to the app unchanged, and let the app read whatever is left.
        chunks: list[bytes] = []
        size = 0
        more_body = True
        while more_body and size <= MAX_BODY_BYTES:
            message = await receive()
            if message["type"] != "http.request":
                more_body = False
                break
            chunk = message.get("body", b"")
            chunks.append(chunk)
            size += len(chunk)
            more_body = message.get("more_body", False)
        head = b"".join(chunks)
        chunks.clear()
        replayed = False

        async def replay_receive() -> Message:
            nonlocal replayed
            if not replayed:
                replayed = True
                return {"type": "http.request", "body": head, "more_body": more_body}
            return await receive()

        status: dict[str, int] = {}
        recorded = False

        def record() -> None:
            nonlocal recorded
            if not recorded:
                recorded = True
                self._record(scope, head[:MAX_BODY_BYTES], size > MAX_BODY_BYTES, status.get("code"))

        async def send_and_watch(message: Message) -> None:
            if message["type"] == "http.response.start":
                status["code"] = message["status"]
            # Before the last chunk leaves, not when the app returns: background tasks (a callback
            # delivery and its retries) run inside the same ASGI call, after the response.
            if message["type"] == "http.response.body" and not message.get("more_body", False):
                record()
            await send(message)

        try:
            await self.app(scope, replay_receive, send_and_watch)
        finally:
            record()  # no-op if already recorded; here when the app never finished a response

    @staticmethod
    def _record(scope: Scope, body: bytes, truncated: bool, status: int | None) -> None:
        app: Any = scope.get("app")
        store = getattr(getattr(app, "state", None), "store", None)
        if store is None or getattr(store, "_conn", None) is None:  # app built but not started (tests)
            return
        method: str = scope.get("method", "")
        partner, datapoint = route_owner(scope)
        headers = redact_headers(scope.get("headers", []))
        try:
            store.log_request(
                {
                    "partner": partner,
                    "datapoint": datapoint,
                    "session_id": headers.get("x-imnot-session"),
                    "method": method,
                    "path": scope.get("path", ""),
                    "query": redact_query(scope.get("query_string", b"").decode("latin-1")),
                    "headers": headers,
                    "body": redact_body(body.decode("utf-8", errors="replace"), headers.get("content-type")),
                    "body_truncated": truncated,
                    "status": status,
                }
            )
        except Exception:  # the journal must never break a mock response
            logger.exception("Request journal: failed to record %s %s", method, scope.get("path"))
