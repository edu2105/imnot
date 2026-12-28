"""
Error responses for ``validate:`` and ``rate_limit:``, with an optional partner-shaped ``error:`` block.

Without ``error:`` the responses keep imnot's shape (422 ``{"detail": [...]}``, 429
``{"detail": "Rate limit exceeded: …"}`` + ``Retry-After``). With it, the YAML decides status,
body and headers, so a mock can answer exactly like the real partner::

    validate:
      body: {id: {required: true}}
      error:
        status: 400
        body: {code: INVALID_REQUEST, message: "{{message}}", details: "{{errors}}"}

Placeholders (in string values of ``body`` and ``headers``):
- ``{{errors}}``: the list of validation errors (whole string → the JSON list itself)
- ``{{message}}``: the same errors joined with "; "
- rate limit only (also in a rule's ``headers:``): ``{{retry_after}}`` (seconds), ``{{limit}}``, ``{{remaining}}``,
  ``{{used}}``, ``{{reset}}`` (Unix seconds), ``{{reset_after}}`` (seconds), ``{{reset_iso}}``, ``{{rule}}``,
  ``{{window}}`` (seconds)

A placeholder from the other block (``{{message}}`` in ``rate_limit.error``) renders empty. In a
header or in XML, a list value is joined with "; ".
"""

from __future__ import annotations

import re
from typing import Any

from fastapi.responses import JSONResponse, Response

from imnot.engine.bodies import body_response, is_xml, xml_escape

_PLACEHOLDER = re.compile(
    r"\{\{\s*(errors|message|retry_after|limit|remaining|used|reset|reset_after|reset_iso|rule|window)\s*\}\}"
)


def _render(value: Any, values: dict[str, Any]) -> Any:
    if isinstance(value, dict):
        return {k: _render(v, values) for k, v in value.items()}
    if isinstance(value, list):
        return [_render(v, values) for v in value]
    if not isinstance(value, str):
        return value
    whole = _PLACEHOLDER.fullmatch(value.strip())
    if whole is not None and whole.group(1) in values:
        return values[whole.group(1)]
    if is_xml(value):
        return _PLACEHOLDER.sub(lambda m: xml_escape(_header_text(values.get(m.group(1), ""))), value)
    return _PLACEHOLDER.sub(lambda m: str(values.get(m.group(1), "")), value)


def _header_text(value: Any) -> str:
    return "; ".join(str(v) for v in value) if isinstance(value, list) else str(value)


def _from_spec(spec: dict[str, Any], values: dict[str, Any], base_headers: dict[str, str]) -> Response:
    headers = dict(base_headers)
    headers.update(render_headers(spec.get("headers") or {}, values))
    if "body" not in spec:
        return Response(status_code=spec["status"], headers=headers)  # no body, not a literal `null`
    return body_response(spec["status"], _render(spec["body"], values), headers)


def validation_error_response(validate: dict[str, Any] | None, errors: list[str]) -> Response:
    spec = (validate or {}).get("error")
    if not spec:
        return JSONResponse(status_code=422, content={"detail": errors})
    return _from_spec(spec, {"errors": errors, "message": "; ".join(errors)}, {})


def rate_limit_response(
    spec: dict[str, Any] | None, detail: str, values: dict[str, Any], base_headers: dict[str, str]
) -> Response:
    if not spec:
        return JSONResponse(status_code=429, content={"detail": detail}, headers=base_headers)
    return _from_spec(spec, values, base_headers)


def render_headers(headers: dict[str, Any], values: dict[str, Any]) -> dict[str, str]:
    """A ``headers:`` mapping of a rate limit rule, with the same placeholders as its ``error:``."""
    return {str(k): _header_text(v) for k, v in _render(headers, values).items()}
