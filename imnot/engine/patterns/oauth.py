"""
OAuth pattern handler.

Responsibilities:
- Expose a factory function `make_oauth_handler` that accepts an EndpointDef
  and returns a FastAPI route coroutine.
- The handler responds with a JWT-shaped JSON body (access_token, token_type,
  expires_in). token_type and expires_in come from the YAML response config;
  access_token is a static hardcoded value suitable for POC / integration testing.
- No payload storage is involved; the response is fully defined by the YAML config.
- With a session (``engine/session_id.py``) the token is ``imnot_<id>``, so the calls made with that token
  stay in the session. The session may come in the token request itself (client_secret=imnot_<id>).
"""

from __future__ import annotations

import json
from typing import Any, Callable
from urllib.parse import parse_qsl

from fastapi import Request, Response
from fastapi.responses import JSONResponse

from imnot.engine.errors import validation_error_response
from imnot.engine.session_id import CREDENTIAL_PREFIX, session_from_credential
from imnot.engine.validator import validate_request
from imnot.loader.yaml_loader import EndpointDef

# A static JWT-shaped token returned for every token request.
# Integration test systems only care that a non-empty Bearer token is present.
_STATIC_ACCESS_TOKEN = (  # nosec B105 — intentional placeholder token for mock use
    "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiJpbW5vdCIsImlhdCI6MH0.SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV_adQssw5c"
)


async def _session_in_body(request: Request) -> str | None:
    """The session in a form or JSON token request: any field whose value is ``imnot_<id>``."""
    try:
        text = (await request.body()).decode("utf-8")
        if text.lstrip().startswith("{"):
            values = list(json.loads(text).values())
        else:
            values = [value for _, value in parse_qsl(text)]
    except (ValueError, RecursionError):
        return None
    return next((sid for v in values if isinstance(v, str) and (sid := session_from_credential(v))), None)


def make_oauth_handler(endpoint: EndpointDef) -> Callable:
    """Return a FastAPI route handler for the given oauth EndpointDef."""

    response_cfg: dict[str, Any] = endpoint.response
    status_code: int = response_cfg.get("status", 200)
    token_type: str = response_cfg.get("token_type", "Bearer")
    expires_in: int = response_cfg.get("expires_in", 3600)
    validate_rules = endpoint.validate

    async def handler(request: Request) -> Response:
        if validate_rules is not None:
            body: Any = None
            if validate_rules.get("body"):
                try:
                    body = await request.json()
                except Exception:
                    body = None
            errors = validate_request(validate_rules, body, request.query_params, request.headers)
            if errors:
                return validation_error_response(validate_rules, errors)

        session_id = request.headers.get("X-Imnot-Session")
        if not session_id:
            session_id = await _session_in_body(request)
            if session_id:
                # Same list the journal reads when the response ends, so this request is recorded in the session.
                request.scope["headers"].append((b"x-imnot-session", session_id.encode("ascii")))
        return JSONResponse(
            status_code=status_code,
            content={
                "access_token": f"{CREDENTIAL_PREFIX}{session_id}" if session_id else _STATIC_ACCESS_TOKEN,
                "token_type": token_type,
                "expires_in": expires_in,
            },
        )

    # Give the handler a unique name so FastAPI doesn't complain about
    # duplicate route function names when multiple partners are loaded.
    handler.__name__ = f"oauth_{endpoint.path.replace('/', '_').strip('_')}"

    return handler
