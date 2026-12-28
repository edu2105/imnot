"""
Callback pattern handler.

Responsibilities:
- Handle the `callback` pattern where imnot receives a submit request from a consumer,
  stores the callback URL, returns the configured status immediately, then fires an
  outbound HTTP call to the callback URL with the stored payload.
- Expose `make_push_handler` (called by the router at startup) and `fire_callback`
  (shared with the retrigger admin route in router.py).
- Expose `make_fire_handler`: an admin route that sends the webhook on demand, with no submit.

Config fields (all under `response:` in the endpoint YAML):
    callback_url_field    — body field, or a path into it (XML too), that contains the callback URL (mutually
                            exclusive with header)
    callback_url_header   — request header that contains the callback URL (mutually exclusive with field)
    body, headers         — what the submit answers, templated; without `body`, {"request_id": …}
    callback_method       — HTTP method for the outbound call (default: POST)
    callback_delay_seconds — seconds to wait before firing (default: 0)
    callback_headers      — extra headers, templated ({{request_id}}, {{body.x}}); a header whose
                            value renders empty or null is not sent
    callback_signature    — {secret, scheme, …}, see engine/signing.py: HMAC of the exact JSON bytes sent; with
                            a signature the body goes as compact JSON via content=, without one via json=
    callback_retries      — {attempts, backoff_seconds}: retry on non-2xx / network error, linear backoff

Delivery settings are captured when the route is registered (restart to change them). The retrigger
admin route reads them from the datapoint's first endpoint. The fire admin route reads them on every
call, from the datapoint's ``webhook:`` block or, without one, from its first endpoint.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from typing import Any, Callable

import httpx
from fastapi import BackgroundTasks, Request
from fastapi.responses import JSONResponse, Response

from imnot.engine.bodies import body_response, read_body, text_body
from imnot.engine.egress import CallbackPolicy
from imnot.engine.errors import validation_error_response
from imnot.engine.metrics import Metrics, get_metrics
from imnot.engine.patterns import no_payload_response
from imnot.engine.session_store import SessionStore
from imnot.engine.signing import signature_headers
from imnot.engine.templating import has_placeholders, lookup, render, request_context
from imnot.engine.validator import validate_request
from imnot.loader.yaml_loader import DatapointDef, EndpointDef

logger = logging.getLogger(__name__)

# WS-Addressing values that mean "no address", such as …/addressing/anonymous in ReplyTo.
_WS_ADDRESSING = ("http://www.w3.org/2005/08/addressing/", "http://schemas.xmlsoap.org/ws/2004/08/addressing/")


def delivery_config(response: dict[str, Any]) -> dict[str, Any]:
    """The callback delivery settings from an endpoint's ``response`` block (see fire_callback)."""
    return {
        "headers": response.get("callback_headers"),
        "signature": response.get("callback_signature"),
        "retries": response.get("callback_retries"),
    }


def make_push_handler(
    partner: str,
    datapoint: DatapointDef,
    endpoint: EndpointDef,
    store: SessionStore,
) -> Callable:
    """Return a route handler for a push submit endpoint.

    The loader (``_parse_endpoint``) guarantees exactly one callback URL source is set.
    """
    dp_name = datapoint.name
    status_code: int = endpoint.response.get("status", 202)
    callback_url_field: str | None = endpoint.response.get("callback_url_field")
    callback_url_header: str | None = endpoint.response.get("callback_url_header")
    callback_method: str = endpoint.response.get("callback_method", "POST").upper()
    callback_delay: float = float(endpoint.response.get("callback_delay_seconds", 0))
    delivery = delivery_config(endpoint.response)
    validate_rules = endpoint.validate

    async def handler(request: Request, background_tasks: BackgroundTasks) -> Response:
        # Parse body unconditionally for push (always has a body when callback_url_field is set)
        parsed_body: Any = None
        if callback_url_field:
            parsed_body = await read_body(request)
            if parsed_body is None:
                return JSONResponse(status_code=400, content={"detail": "Invalid JSON body"})
            if not isinstance(parsed_body, dict):
                return JSONResponse(
                    status_code=400,
                    content={"detail": f"Request body must be a JSON object with the field '{callback_url_field}'"},
                )

        # Validate before extracting callback URL
        if validate_rules is not None:
            errors = validate_request(
                validate_rules,
                parsed_body,
                request.query_params,
                request.headers,
            )
            if errors:
                return validation_error_response(validate_rules, errors)

        # Extract callback URL from body or header
        if callback_url_field:
            callback_url: Any = parsed_body.get(callback_url_field)
            if callback_url is None:  # a path: Envelope.Header.ReplyTo.Address
                callback_url = lookup({"body": parsed_body}, f"body.{callback_url_field}")
            if not callback_url:
                return JSONResponse(
                    status_code=400,
                    content={"detail": f"Missing required field '{callback_url_field}' in request body"},
                )
            if not isinstance(callback_url, str):
                return JSONResponse(
                    status_code=400,
                    content={"detail": f"Field '{callback_url_field}' must be a string with the callback URL"},
                )
        else:
            callback_url = request.headers.get(callback_url_header)  # type: ignore[arg-type]
            if not callback_url:
                return JSONResponse(
                    status_code=400,
                    content={"detail": f"Missing required header '{callback_url_header}'"},
                )

        if callback_url.startswith(_WS_ADDRESSING):
            return JSONResponse(
                status_code=422,
                content={
                    "detail": f"'{callback_url}' is not an address: it asks for the answer in this same response. "
                    "For those requests use a 'fetch' or 'static' datapoint, with 'match:' if they share the path"
                },
            )

        policy: CallbackPolicy = getattr(request.app.state, "callback_policy", None) or CallbackPolicy()
        problem = await policy.problem(callback_url)
        if problem:
            return JSONResponse(status_code=422, content={"detail": f"Callback URL {problem}"})

        if parsed_body is None:
            # Header mode never needed the body; parse it anyway so {{body.x}} works in the callback.
            parsed_body = await read_body(request)

        session_id: str | None = request.headers.get("X-Imnot-Session")
        push_uuid = store.store_push_request(
            partner=partner,
            datapoint=dp_name,
            session_id=session_id,
            callback_url=callback_url,
            callback_method=callback_method,
        )

        context = request_context(request, parsed_body, request_id=push_uuid)
        background_tasks.add_task(
            fire_callback,
            store=store,
            partner=partner,
            datapoint=dp_name,
            session_id=session_id,
            callback_url=callback_url,
            callback_method=callback_method,
            delay=callback_delay,
            context=context,
            delivery=delivery,
            policy=policy,
            metrics=get_metrics(request.app),
        )

        headers = {k: v for k, v in render(endpoint.response.get("headers") or {}, context).items() if v is not None}
        body = render(endpoint.response.get("body", {"request_id": push_uuid}), context)
        if body in (None, ""):  # an acknowledgement with nothing in it
            return Response(status_code=status_code, headers={k: str(v) for k, v in headers.items()})
        return body_response(status_code, body, headers)

    handler.__name__ = f"callback_submit_{partner}_{dp_name}"
    return handler


async def fire_callback(
    store: SessionStore,
    partner: str,
    datapoint: str,
    session_id: str | None,
    callback_url: str,
    callback_method: str,
    delay: float = 0,
    context: dict[str, Any] | None = None,
    delivery: dict[str, Any] | None = None,
    policy: CallbackPolicy | None = None,
    metrics: Metrics | None = None,
    payload: Any = None,
) -> dict[str, Any]:
    """Resolve the stored payload, render its placeholders with *context*, and deliver it.

    Exported so the retrigger admin route can call it directly. *context* comes from the submit
    request (``templating.request_context``); a retrigger only knows the ``request_id``.
    *delivery* is ``delivery_config(endpoint.response)``: extra headers, an HMAC signature and retries.
    *policy* (``egress.CallbackPolicy``) is checked again before every attempt, after a fresh DNS lookup.
    *metrics*, when on, counts the outcome: delivered, failed (after the last attempt), refused or skipped.
    *payload*, when given, is sent instead of the stored one.

    Returns ``{"status": <outcome>, "attempts": [{"status": 500}, {"error": "…"}, …]}``.
    """
    tried: list[dict[str, Any]] = []

    def outcome(result: str) -> dict[str, Any]:
        if metrics is not None:
            metrics.observe_callback(partner, datapoint, result)
        return {"status": result, "attempts": tried}

    policy = policy or CallbackPolicy()
    if delay > 0:
        await asyncio.sleep(delay)

    if payload is None:
        payload = store.resolve_payload(partner, datapoint, session_id)
    if payload is None:
        logger.warning(
            "Callback: no payload found for %s/%s (session=%s) — callback to %s skipped",
            partner,
            datapoint,
            session_id,
            callback_url,
        )
        return outcome("skipped")
    if context is not None and has_placeholders(payload):
        payload = render(payload, context)

    delivery = delivery or {}
    rendered_headers = render(delivery.get("headers") or {}, context or {})
    # A header whose placeholder has no value (e.g. {{body.x}} on a retrigger) is left out, not sent as "None".
    headers = {str(k): str(v) for k, v in rendered_headers.items() if v not in (None, "")}
    request_kwargs: dict[str, Any] = {"json": payload}
    signature = delivery.get("signature")
    signed_body = b""
    text = text_body(payload, headers)
    if text is not None:
        signed_body = text[0]
        headers = {k: v for k, v in headers.items() if k.lower() != "content-type"} | {"Content-Type": text[1]}
        request_kwargs = {"content": signed_body}
    elif signature:
        # Sign the exact bytes sent, so the receiver can verify them like a real partner webhook.
        signed_body = json.dumps(payload, separators=(",", ":")).encode()
        headers.setdefault("Content-Type", "application/json")
        request_kwargs = {"content": signed_body}
    # The same id on every retry, so the receiver can recognise a redelivery.
    event_id = str((context or {}).get("request_id") or uuid.uuid4())
    retries = delivery.get("retries") or {}
    attempts = int(retries.get("attempts", 1))
    backoff = float(retries.get("backoff_seconds", 1))

    for attempt in range(1, attempts + 1):
        problem = await policy.problem(callback_url)
        if problem:
            logger.error("Callback: to %s refused: the URL %s", callback_url, problem)
            return outcome("refused")
        if signature:  # per attempt: receivers reject an old timestamp, so senders sign each retry again
            headers.update(signature_headers(signature, signed_body, event_id, int(time.time())))
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.request(callback_method, callback_url, headers=headers, **request_kwargs)
            tried.append({"status": resp.status_code})
            if resp.is_success:
                logger.info("Callback: delivered to %s — HTTP %d (attempt %d)", callback_url, resp.status_code, attempt)
                return outcome("delivered")
            logger.error(
                "Callback: to %s returned non-2xx status %d (attempt %d/%d)",
                callback_url,
                resp.status_code,
                attempt,
                attempts,
            )
        except Exception as exc:
            tried.append({"error": f"{type(exc).__name__}: {exc}"})
            logger.error("Callback: to %s failed: %s (attempt %d/%d)", callback_url, exc, attempt, attempts)
        if attempt < attempts:
            await asyncio.sleep(backoff * attempt)  # linear backoff: 1×, 2×, 3× backoff_seconds
    return outcome("failed")


_FIRE_KEYS = {"url", "payload", "request_id"}


def make_fire_handler(partner: str, datapoint: DatapointDef, store: SessionStore) -> Callable:
    """``POST /imnot/admin/{partner}/{datapoint}/callback/fire``: send the webhook now, with no submit.

    Body (optional): ``{url, payload, request_id}``. ``url`` defaults to ``webhook.url`` in the YAML,
    ``payload`` to the uploaded one (the session's, with ``X-Imnot-Session``), ``request_id`` to a new id;
    repeating one delivers the same event again. Answers when the delivery ends, retries included, with
    what the receiver answered.
    """
    dp_name = datapoint.name

    def error(status: int, detail: str) -> JSONResponse:
        return JSONResponse(status_code=status, content={"detail": detail})

    def current(request: Request) -> DatapointDef:
        """The datapoint as last loaded: a reload does not register this route again."""
        loaded = (dp for p in request.app.state.partners if p.partner == partner for dp in p.datapoints)
        return next((dp for dp in loaded if dp.name == dp_name), datapoint)

    async def handler(request: Request) -> Response:
        raw = await request.body()
        try:
            body = json.loads(raw) if raw.strip() else {}
        except (ValueError, RecursionError):
            return error(400, "Invalid JSON body")
        if not isinstance(body, dict) or set(body) - _FIRE_KEYS:
            return error(400, f"The body must be a JSON object with keys {sorted(_FIRE_KEYS)}, all optional")

        dp = current(request)
        webhook = dp.webhook
        if webhook is None:
            response = dp.endpoints[0].response
            delivery, method = delivery_config(response), response.get("callback_method", "POST")
        else:
            delivery, method = {k: webhook.get(k) for k in ("headers", "signature", "retries")}, webhook.get("method")

        url = body.get("url") or (webhook or {}).get("url")
        if not isinstance(url, str) or not url:
            return error(400, "Say where to send it: 'url' in the body, or 'webhook.url' in partner.yaml")
        request_id = body.get("request_id") or str(uuid.uuid4())
        # It may go in a header (id_header, callback_headers), so only what a header can carry.
        if not isinstance(request_id, str) or not request_id.isascii() or not request_id.isprintable():
            return error(400, "'request_id' must be a string of printable ASCII characters")
        policy: CallbackPolicy = getattr(request.app.state, "callback_policy", None) or CallbackPolicy()
        problem = await policy.problem(url)
        if problem:
            return error(422, f"Webhook URL {problem}")

        session_id = request.headers.get("X-Imnot-Session") or None
        payload = body.get("payload")
        if payload is None and store.resolve_payload(partner, dp_name, session_id) is None:
            return no_payload_response(partner, dp_name, session_id)
        result = await fire_callback(
            store=store,
            partner=partner,
            datapoint=dp_name,
            session_id=session_id,
            callback_url=url,
            callback_method=(method or "POST").upper(),
            context={"request_id": request_id},
            delivery=delivery,
            policy=policy,
            metrics=get_metrics(request.app),
            payload=payload,
        )
        return JSONResponse({"status": result["status"], "request_id": request_id, "url": url, **result})

    handler.__name__ = f"admin_fire_{partner}_{dp_name}"
    return handler
