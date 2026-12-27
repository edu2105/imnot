"""
FastAPI application factory.

Responsibilities:
- Create and configure the FastAPI app instance.
- Initialise the SessionStore and load partner definitions.
- Delegate route registration to the dynamic router.
- Tear down the store cleanly on shutdown via the FastAPI lifespan hook.
- Expose `create_app()` as the single entry point used by both the CLI and tests.
- Expose `create_app_from_env()` as a uvicorn factory for --reload mode.
"""

from __future__ import annotations

import logging
import os
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import AsyncGenerator

from fastapi import FastAPI
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request

from imnot.config import UIConfig, load_config
from imnot.engine.egress import CallbackPolicy
from imnot.engine.journal import JournalMiddleware
from imnot.engine.limits import DEFAULT_MAX_REQUEST_BYTES, RequestSizeLimitMiddleware
from imnot.engine.metrics import METRICS_PATH, register_metrics
from imnot.engine.router import _IMNOT_VERSION, register_routes, seed_payloads
from imnot.engine.session_id import SessionMiddleware
from imnot.engine.session_store import SessionStore
from imnot.engine.stress import StressStore
from imnot.loader.yaml_loader import load_partners

logger = logging.getLogger(__name__)
_http_logger = logging.getLogger("imnot.http")

DEFAULT_PARTNERS_DIR = Path("partners")
DEFAULT_DB_PATH = Path("imnot.db")


class LoggingMiddleware(BaseHTTPMiddleware):
    """Log every HTTP request/response to the imnot.http stream, excluding /healthz and /imnot/metrics."""

    async def dispatch(self, request: Request, call_next):  # type: ignore[override]
        if request.url.path in ("/healthz", METRICS_PATH):
            return await call_next(request)

        request_id = request.headers.get("X-Request-ID") or str(uuid.uuid4())
        start = time.monotonic()
        response = await call_next(request)
        duration_ms = int((time.monotonic() - start) * 1000)

        session_id = request.headers.get("X-Imnot-Session")
        partner = request.path_params.get("partner") if request.path_params else None
        datapoint = request.path_params.get("datapoint") if request.path_params else None

        fields = {
            "method": request.method,
            "path": request.url.path,
            "status": response.status_code,
            "duration_ms": duration_ms,
            "request_id": request_id,
            "partner": partner,
            "datapoint": datapoint,
            "session": session_id,
        }
        _http_logger.info(
            "%s %s %d %dms%s%s%s",
            request.method,
            request.url.path,
            response.status_code,
            duration_ms,
            f" partner={partner}" if partner else "",
            f" datapoint={datapoint}" if datapoint else "",
            f" session={session_id}" if session_id else "",
            extra={"fields": {k: v for k, v in fields.items() if v is not None}},  # used by JSON logs
        )

        response.headers["X-Request-ID"] = request_id
        return response


def create_app(
    partners_dir: Path | None = DEFAULT_PARTNERS_DIR,
    db_path: Path = DEFAULT_DB_PATH,
    admin_key: str | None = None,
    base_url: str = "http://localhost:8000",
    default_limit: int = 50,
    ui_config: UIConfig | None = None,
    stateless: bool = False,
    instance_name: str | None = None,
    callback_allowed_hosts: str | None = None,
    metrics_enabled: bool = False,
    max_request_bytes: int = DEFAULT_MAX_REQUEST_BYTES,
) -> FastAPI:
    """Build and return a fully configured FastAPI application.

    A fresh SessionStore and partner list are created on every call, so tests
    can call this multiple times without shared state.

    If *admin_key* is provided, all ``/imnot/admin/*`` endpoints require
    ``Authorization: Bearer <admin_key>``.

    With *stateless*, partners created, edited or deleted through the admin API live in memory only
    (nothing is written to *partners_dir*), and a reload goes back to what *partners_dir* holds.

    *instance_name* is a free-text label (a team, an environment) reported by ``/healthz`` and shown
    in the admin UI, so users can tell several imnot servers apart.

    *callback_allowed_hosts* restricts where ``callback`` deliveries may go (``egress.CallbackPolicy``;
    raises ValueError on a bad entry). Link-local and metadata addresses are refused either way.

    *metrics_enabled* serves Prometheus metrics at ``GET /imnot/metrics`` (``imnot.engine.metrics``).

    A request body larger than *max_request_bytes* gets ``413`` on every route (``imnot.engine.limits``).
    """
    callback_policy = CallbackPolicy.parse(callback_allowed_hosts)
    store = SessionStore(db_path=db_path)
    stress_store = StressStore(db_path=db_path)
    partners = load_partners(partners_dir) if partners_dir is not None else []

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
        store.init()
        stress_store.init()
        seed_payloads(store, partners)  # needs an initialised store, so not in register_routes
        logger.info("imnot starting — %d partner(s) loaded", len(partners))
        if admin_key:
            logger.info("Admin endpoints protected by Bearer token auth")
        yield
        stress_store.close()
        store.close()
        logger.info("imnot shut down")

    app = FastAPI(
        title="imnot",
        description="Stateful API mock server for integration testing",
        version=_IMNOT_VERSION,
        lifespan=lifespan,
    )

    app.state.stress_store = stress_store
    app.state.stateless = stateless
    app.state.instance_name = instance_name
    app.state.callback_policy = callback_policy
    # Added first = innermost: the HTTP log, the journal and the metrics all see its 413.
    app.add_middleware(RequestSizeLimitMiddleware, max_bytes=max_request_bytes)
    app.add_middleware(LoggingMiddleware)
    app.add_middleware(JournalMiddleware)
    if metrics_enabled:
        register_metrics(app, _IMNOT_VERSION)
    register_routes(
        app,
        partners,
        store,
        admin_key=admin_key,
        partners_dir=partners_dir,
        base_url=base_url,
        default_limit=default_limit,
        ui_config=ui_config,
    )
    app.add_middleware(SessionMiddleware)  # last = outermost: auth, journal, logs and metrics see its result
    return app


def create_app_from_env() -> FastAPI:
    """Uvicorn factory used when ``imnot start --reload`` is active.

    Configuration is read from environment variables set by the CLI before
    handing control to uvicorn:

    - ``IMNOT_PARTNERS_DIR``  (default: ``partners``)
    - ``IMNOT_DB_PATH``       (default: ``imnot.db``)
    - ``IMNOT_ADMIN_KEY``     (default: none)
    - ``IMNOT_BASE_URL``      (default: ``base_url`` from ``imnot.toml``)
    - ``IMNOT_INSTANCE_NAME`` (default: none)
    - ``IMNOT_CALLBACK_ALLOWED_HOSTS`` (default: none)

    - ``IMNOT_CONFIG_PATH``   (default: ``imnot.toml`` in the CWD)

    ``default_limit``, the request size limit and the UI config are read from ``imnot.toml`` via ``load_config()``.
    """
    partners_dir_env = os.environ.get("IMNOT_PARTNERS_DIR", str(DEFAULT_PARTNERS_DIR))
    partners_dir = Path(partners_dir_env) if partners_dir_env else None
    db_path = Path(os.environ.get("IMNOT_DB_PATH", str(DEFAULT_DB_PATH)))
    admin_key = os.environ.get("IMNOT_ADMIN_KEY") or None

    config_path: Path | None = None
    config_search = Path(os.environ.get("IMNOT_CONFIG_PATH", "imnot.toml"))
    if config_search.exists():
        config_path = config_search
    config = load_config(config_path)
    default_limit = config.pagination.default_limit

    return create_app(
        partners_dir=partners_dir,
        db_path=db_path,
        admin_key=admin_key,
        base_url=os.environ.get("IMNOT_BASE_URL") or config.server.base_url,
        instance_name=os.environ.get("IMNOT_INSTANCE_NAME") or None,
        callback_allowed_hosts=os.environ.get("IMNOT_CALLBACK_ALLOWED_HOSTS") or None,
        metrics_enabled=config.metrics.enabled,
        max_request_bytes=config.limits.max_request_bytes,
        default_limit=default_limit,
        ui_config=config.ui,
    )
