"""
``match:``: several endpoints on one method and path, told apart by what the request says.

For APIs with a single URL, where the message decides the operation (SOAP, HTNG, JSON-RPC)::

    match: body.Envelope.Body.CreateReservation          # it is in the request
    match: {headers.SOAPAction: "urn:create"}            # it has this value (or one of a list)

The first endpoint of the file whose conditions all hold answers; one with no ``match:`` answers the rest.
The loader gives each of them a ``variant`` (its conditions as text), so its route is known as
``/pms when body.…`` and never mistaken for the plain ``/pms``.
"""

from __future__ import annotations

import inspect
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any

from fastapi import BackgroundTasks, Request
from fastapi.responses import JSONResponse, Response

from imnot.engine.bodies import read_body
from imnot.engine.templating import lookup, request_context

_SOURCE = re.compile(r"(?:body|query|headers|path)(?:\.[^\s{}.]+)+")
DEFAULT = "nothing else matches"


def parse_match(raw: Any) -> dict[str, list[str] | None]:
    """``{where to look: accepted values, or None for "is there"}``. Raises ValueError if *raw* is not valid."""
    if isinstance(raw, str):
        raw = [raw]
    if isinstance(raw, list):
        conditions: dict[Any, Any] = dict.fromkeys(str(source) for source in raw)
    elif isinstance(raw, dict):
        conditions = {}
        for source, value in raw.items():
            values = value if isinstance(value, list) else [value]
            if not values or any(not isinstance(v, str | int | float) for v in values):
                raise ValueError(f"the value of '{source}' must be text, a number, true or false, or a list of them")
            conditions[source] = [_text(v) for v in values]
    else:
        conditions = {}
    if not conditions or not all(isinstance(s, str) and _SOURCE.fullmatch(s) for s in conditions):
        raise ValueError(
            "'match' says where to look: body.<field>, headers.<name>, query.<name> or path.<name>, "
            f"alone, in a list, or with the value it must have (got {raw!r})"
        )
    return conditions


def describe(conditions: dict[str, list[str] | None]) -> str:
    return " and ".join(s if values is None else f"{s} is {' or '.join(values)}" for s, values in conditions.items())


def _text(value: Any) -> str:
    """As text, so that ``3`` in the YAML is ``3`` in XML. SOAPAction usually comes in quotes."""
    if isinstance(value, bool):
        return str(value).lower()
    return str(value).strip().strip('"')


def holds(conditions: dict[str, list[str] | None], context: dict[str, Any]) -> bool:
    for source, values in conditions.items():
        found = lookup(context, source)
        if found is None:
            return False
        if values is not None and (isinstance(found, dict | list) or _text(found) not in values):
            return False
    return True


@dataclass
class Variant:
    owner: str  # "partner/datapoint"
    conditions: dict[str, list[str] | None] | None  # None: the one that answers the rest
    handler: Callable


def make_dispatcher(variants: dict[str, Variant]) -> Callable:
    """The handler of a shared route. *variants* is live: a reload adds to it and removes from it."""

    async def dispatch(request: Request, background_tasks: BackgroundTasks) -> Response:
        ordered = sorted(variants.values(), key=lambda v: v.conditions is None)  # stable: the default goes last
        needs_body = any(s.startswith("body.") for v in ordered for s in v.conditions or {})
        context = request_context(request, await read_body(request) if needs_body else None)
        for variant in ordered:
            if variant.conditions is None or holds(variant.conditions, context):
                # The path alone does not say whose request it is: the journal and the metrics read this.
                request.scope["imnot.owner"] = variant.owner
                takes_tasks = "background_tasks" in inspect.signature(variant.handler).parameters
                extra = {"background_tasks": background_tasks} if takes_tasks else {}
                return await variant.handler(request=request, **extra)
        return JSONResponse(status_code=404, content={"detail": _nothing_matched(v.conditions for v in ordered)})

    return dispatch


def _nothing_matched(conditions: Iterable[dict[str, list[str] | None] | None]) -> str:
    known = "; ".join(describe(c) for c in conditions if c)
    return f"No endpoint on this path matches the request. They match: {known}"
