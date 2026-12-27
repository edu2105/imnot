"""
Sessions for clients that cannot send ``X-Imnot-Session``.

Most integrations own their HTTP client (often a vendor SDK), so a test cannot add a header to it. It
can nearly always change two things: the base URL and the credentials. Both can carry the session:

- base URL ``http://imnot:8000/imnot/s/<id>``: the prefix is removed before routing;
- a credential ``imnot_<id>``: the whole value of any header, with or without a scheme
  (``Authorization: Bearer imnot_<id>``, ``X-Api-Key: imnot_<id>``), or the user or password of Basic auth.
  The ``oauth`` pattern also takes it from the token request and answers a token that carries it on.

``SessionMiddleware`` turns either into the ``X-Imnot-Session`` header, so everything behind it (handlers,
journal, logs) keeps reading that one header. An explicit header wins, then the prefix, then a credential.

It never touches imnot's own routes: an admin key that looks like ``imnot_…`` is not a session, and
``/imnot/s/<id>/imnot/admin/…`` is not a second way into the admin API (it is a 404).
"""

from __future__ import annotations

import base64
import re

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from imnot.loader.yaml_loader import is_reserved_path

SESSION_ID_PATTERN = r"[A-Za-z0-9._:-]{1,128}"
URL_PREFIX = "/imnot/s/"  # under /imnot/, which partners cannot declare paths in
CREDENTIAL_PREFIX = "imnot_"
SCOPE_PREFIX_KEY = "imnot.session_prefix"  # what page_number_url puts in front of its absolute links

_HEADER = b"x-imnot-session"
_PREFIXED_PATH = re.compile(rf"{URL_PREFIX}({SESSION_ID_PATTERN})(/.*)", re.DOTALL)
_CREDENTIAL = re.compile(rf"(?:[A-Za-z][A-Za-z0-9-]* +)?{CREDENTIAL_PREFIX}({SESSION_ID_PATTERN})")


def session_from_credential(value: str) -> str | None:
    """The session id in a credential ``imnot_<id>`` or ``<scheme> imnot_<id>``, or None."""
    match = _CREDENTIAL.fullmatch(value.strip())
    return match.group(1) if match else None


def _session_from_headers(headers: list[tuple[bytes, bytes]]) -> str | None:
    for name, raw in headers:
        value = raw.decode("latin-1")
        found = session_from_credential(value)
        if found:
            return found
        if name == b"authorization" and value[:6].lower() == "basic ":
            try:
                decoded = base64.b64decode(value[6:].strip(), validate=True).decode("utf-8")
            except ValueError:  # bad base64 or not UTF-8 (UnicodeDecodeError is a ValueError)
                continue
            for part in decoded.split(":", 1):
                found = session_from_credential(part)
                if found:
                    return found
    return None


class SessionMiddleware:
    """Must be the outermost middleware: the others read the path and the header it sets."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        prefixed = _PREFIXED_PATH.fullmatch(scope["path"])
        path = prefixed.group(2) if prefixed else scope["path"]
        if is_reserved_path(path):
            await self.app(scope, receive, send)
            return

        headers = list(scope["headers"])
        explicit = any(name == _HEADER and value for name, value in headers)
        session_id = prefixed.group(1) if prefixed else None
        if not explicit:
            session_id = session_id or _session_from_headers(headers)
            if session_id:
                # An empty header counts as absent, and the first one would win if it stayed.
                headers = [(name, value) for name, value in headers if name != _HEADER]
                headers.append((_HEADER, session_id.encode("ascii")))
        scope = {**scope, "headers": headers, "path": path}

        if not prefixed:
            await self.app(scope, receive, send)
            return

        prefix = f"{URL_PREFIX}{prefixed.group(1)}"
        scope[SCOPE_PREFIX_KEY] = prefix
        if scope.get("raw_path"):
            scope["raw_path"] = b"/" + scope["raw_path"].split(b"/", 4)[-1]  # drop /imnot/s/<id>

        async def send_with_prefix(message: Message) -> None:
            # A Location like /partner/jobs/1 is relative to the host: without the prefix, the client
            # that follows it would leave the session.
            if message["type"] == "http.response.start":
                message = {
                    **message,
                    "headers": [
                        (name, prefix.encode("ascii") + value)
                        if name.lower() == b"location" and value.startswith(b"/") and not value.startswith(b"//")
                        else (name, value)
                        for name, value in message.get("headers", [])
                    ],
                }
            await send(message)

        await self.app(scope, receive, send_with_prefix)
