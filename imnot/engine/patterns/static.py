"""
Static pattern handler.

Responsibilities:
- Expose a factory function `make_static_handler` that accepts partner/datapoint
  names, an EndpointDef, and a mutable *configs* dict.
- The handler responds with exactly the JSON body defined under `response.body`
  in the YAML. No payload storage, no session state.
- The configs dict is shared with the reload machinery: when a YAML file is
  updated and the reload endpoint is called, the entry for this handler's key
  is overwritten and subsequent requests immediately serve the new body.
- Use this pattern for any endpoint whose response is fully known at YAML
  authoring time (e.g. non-standard token endpoints, health checks, fixed
  capability documents). For a standard OAuth JWT response use the `oauth`
  pattern instead.
"""

from __future__ import annotations

import json
from typing import Any, Callable

from fastapi import Request, Response
from fastapi.responses import JSONResponse

from imnot.engine.errors import validation_error_response
from imnot.engine.templating import render_response
from imnot.engine.validator import validate_request
from imnot.loader.yaml_loader import EndpointDef


def make_static_handler(
    partner_name: str,
    dp_name: str,
    endpoint: EndpointDef,
    configs: dict[tuple, dict[str, Any]],
) -> Callable:
    """Return a FastAPI route handler for the given static EndpointDef.

    *configs* is a mutable dict shared with the router's reload machinery.
    The handler reads its response config from *configs* on every request so
    that a YAML edit followed by ``POST /imnot/admin/reload`` takes effect
    immediately without restarting the server.

    Validation rules are closure-captured at construction time and are not
    hot-reloadable (a restart is required to pick up validate: changes).
    """
    key = (partner_name, dp_name, endpoint.method.upper(), endpoint.path)
    configs[key] = endpoint.response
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

        cfg = configs[key]
        body_val = cfg.get("body")
        if body_val is None:
            body_val = {}
        elif isinstance(body_val, str):
            try:
                body_val = json.loads(body_val)
            except (ValueError, TypeError):
                pass
        headers = {str(k): str(v) for k, v in (cfg.get("headers") or {}).items()}
        status = cfg.get("status", 200)
        if status in (204, 304):  # HTTP does not allow a body here
            return Response(status_code=status, headers=headers)
        body_val = await render_response(body_val, request)
        return JSONResponse(status_code=status, content=body_val, headers=headers)

    handler.__name__ = f"static_{endpoint.method}_{endpoint.path.replace('/', '_').strip('_')}"

    return handler
