"""
Limits that keep a shared instance alive under traffic nobody authenticated.

- ``RequestSizeLimitMiddleware``: a request body larger than ``[limits] max_request_bytes`` gets ``413``.
  Without it a few huge POSTs fill the memory: every handler that reads the body joins all of it.
- ``count_call``: the in-memory call counters (``fail.first_n``, polling ``pending``) hold at most
  ``MAX_COUNTERS`` keys; the oldest key goes first.

The row caps of the SQLite tables live in ``session_store.py`` (``MAX_TRACKED_ROWS``).
"""

from __future__ import annotations

import json
from typing import Any, Hashable

from starlette.types import ASGIApp, Message, Receive, Scope, Send

DEFAULT_MAX_REQUEST_BYTES = 16 * 1024 * 1024
MAX_COUNTERS = 10_000


def count_call(counters: dict[Any, int], key: Hashable) -> int:
    """Return how many times *key* was seen before this call, and count this one.

    *counters* never grows past ``MAX_COUNTERS`` keys: a new key evicts the oldest one (dicts keep
    insertion order), whose count starts again from zero if it ever comes back.
    """
    seen = counters.get(key, 0)
    if key not in counters and len(counters) >= MAX_COUNTERS:
        del counters[next(iter(counters))]
    counters[key] = seen + 1
    return seen


class _BodyTooLarge(Exception):
    """Raised from ``receive`` so the app stops reading a body that is over the limit."""


class RequestSizeLimitMiddleware:
    """Pure ASGI: answer ``413`` to a request whose body is larger than *max_bytes*.

    A declared ``Content-Length`` over the limit is refused before the app runs. A body without one
    (chunked) is counted as the app reads it; past the limit the read is aborted and whatever the app
    answers is replaced by the 413, so a handler that swallows the error cannot turn it into a 200.
    """

    def __init__(self, app: ASGIApp, max_bytes: int = DEFAULT_MAX_REQUEST_BYTES) -> None:
        self.app = app
        self.max_bytes = max_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        declared = dict(scope.get("headers", [])).get(b"content-length", b"")
        if declared.isdigit() and int(declared) > self.max_bytes:
            await self._send_413(send)
            return

        received = 0
        too_large = False
        started = False

        async def counting_receive() -> Message:
            nonlocal received, too_large
            if too_large:
                raise _BodyTooLarge
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > self.max_bytes:
                    too_large = True
                    raise _BodyTooLarge
            return message

        async def guarded_send(message: Message) -> None:
            nonlocal started
            if too_large and not started:
                return  # the app's answer to a body it could not read; the 413 below replaces it
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        try:
            await self.app(scope, counting_receive, guarded_send)
        except _BodyTooLarge:
            pass
        if too_large and not started:
            await self._send_413(send)

    async def _send_413(self, send: Send) -> None:
        body = json.dumps({"detail": f"Request body too large: the limit is {self.max_bytes} bytes"}).encode()
        await send(
            {
                "type": "http.response.start",
                "status": 413,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(body)).encode()),
                    (b"connection", b"close"),
                ],
            }
        )
        await send({"type": "http.response.body", "body": body})
