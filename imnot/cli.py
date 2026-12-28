"""
CLI entry point for imnot.

Responsibilities:
- Provide the `imnot` command group via Click.
- `imnot start`:         load partner YAMLs, build the FastAPI app, launch Uvicorn.
- `imnot import openapi`: create a partner from an OpenAPI or Swagger document.
- `imnot status`:        show active sessions in the store.
- `imnot routes`:        list all consumer and admin endpoints for loaded partners.
- `imnot payload get`:   print the current global payload for a datapoint.
- `imnot payload set`:   upload a global payload for a datapoint from a JSON file.
- `imnot sessions clear`: wipe all sessions from the store.
"""

from __future__ import annotations

import ipaddress
import json
import logging
import os
import signal
import sys
import time
from collections import Counter
from pathlib import Path

import click
import httpx
import uvicorn
import yaml

from imnot.api.server import create_app
from imnot.config import ConfigError, load_config
from imnot.engine.bodies import is_xml, parse_payload
from imnot.engine.egress import CallbackPolicy
from imnot.engine.session_store import SessionStore
from imnot.loader.yaml_loader import PAYLOAD_PATTERNS, load_partners, load_payload_files, parse_partner_yaml
from imnot.logging_setup import JsonFormatter, configure_logging, uvicorn_log_config
from imnot.openapi_import import convert, parse_document
from imnot.partners import EXAMPLE_PARTNERS, register_partner, write_example_partner, write_payloads
from imnot.postman import build_postman_collection, collection_stats

DEFAULT_PARTNERS_DIR = "partners"
DEFAULT_DB = Path("imnot.db")
_INSTANCE_NAME_MAX = 64
_ADMIN_KEY_MIN_LENGTH = 16

_IMNOT_TOML_TEMPLATE = """\
# imnot.toml — runtime configuration for imnot
# All values shown are defaults. Uncomment and change what you need.
# Every [logging], [pagination], [ui], [metrics] and [limits] key can also be set as IMNOT_<SECTION>_<KEY>
# (e.g. IMNOT_LOGGING_FORMAT=json, IMNOT_UI_ENABLED=false); the variable wins over this file.

[server]
# host = "127.0.0.1"                   # bind host
# port = 8000                          # bind port
# partners_dir = "partners"            # path to partner YAML directory
# db = "imnot.db"                      # path to SQLite database file
# base_url = "http://localhost:8000"   # used in generated Postman collections
# stop_timeout_seconds = 5             # seconds to wait for graceful shutdown

[logging]
# log_dir = "logs"                        # directory for log files (default: logs/)
# max_bytes = 10485760                    # rotate when log file reaches this size (10 MB)
# backup_name_format = "date"             # "date" (2026-04-20) or "epoch" (1745789123)
# archived_logs_dir = "./archived"        # rotated backups, relative to log_dir
# debug = false                           # enable DEBUG-level logs
# stdout = false                          # also emit to stdout (useful for Docker/ECS)
# format = "text"                         # "text" or "json" (one JSON object per line)

# [pagination]
# default_limit = 50                      # default page size for paginated pattern endpoints

[ui]
# enabled = true                          # set to false to disable the admin UI entirely
# default_theme = "dark"                  # "light", "dark", or "system"

# [metrics]
# enabled = false                         # Prometheus metrics at GET /imnot/metrics (no auth)

# [limits]
# max_request_bytes = 16777216            # a larger request body gets 413 (16 MiB)
"""


def _resolve_config(db_path: Path | None = None) -> Path | None:
    """Walk up from CWD looking for imnot.toml. Returns path if found, None otherwise.

    If *db_path* is provided, its parent directory is checked first — this handles
    deployments where the DB lives in a writable subdirectory (e.g. /app/data in Docker)
    while CWD is a read-only parent (e.g. /app).
    """
    if db_path is not None:
        candidate = db_path.parent / "imnot.toml"
        if candidate.exists():
            return candidate
    current = Path.cwd()
    while True:
        candidate = current / "imnot.toml"
        if candidate.exists():
            return candidate
        parent = current.parent
        if parent == current:
            return None
        current = parent


def _is_loopback_host(host: str) -> bool:
    """True when *host* is only reachable from this machine (``127.0.0.1``, ``::1``, ``localhost``)."""
    if host.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host.strip("[]")).is_loopback
    except ValueError:
        return False  # another name: assume the network can reach it


def _load_config(path: Path | None):
    """``load_config`` with a bad IMNOT_LOGGING_* / IMNOT_UI_* / IMNOT_PAGINATION_* value as a usage error."""
    try:
        return load_config(path)
    except ConfigError as exc:
        raise click.UsageError(str(exc)) from exc


def _setup_logging(log_dir: Path | None = None) -> logging.Logger:
    """Configure logging from imnot.toml (if found) and return the imnot.cli logger."""
    config = _load_config(_resolve_config())
    resolved = Path(config.logging.log_dir)
    if not resolved.is_absolute():
        # Prefer the DB directory (guaranteed writable) over CWD, which may be read-only
        # in container environments.  Fall back to CWD if the DB can't be located.
        if log_dir is None:
            try:
                log_dir = _resolve_db(config.server.db).parent
            except (FileNotFoundError, Exception):
                log_dir = Path.cwd()
        resolved = (log_dir / resolved).resolve()
    configure_logging(config.logging, resolved)
    return logging.getLogger("imnot.cli")


def _resolve_partners_dir(given: str) -> Path:
    """Resolve the partners directory path.

    If *given* exists relative to the current working directory, return it.
    Otherwise walk up the directory tree until a matching subdirectory is found.
    Raises ``FileNotFoundError`` if nothing is found.
    """
    given_path = Path(given)
    if given_path.is_absolute():
        if not given_path.is_dir():
            raise FileNotFoundError(f"Partners directory '{given}' not found.")
        return given_path
    if given_path.is_dir():
        return given_path.resolve()
    # Walk up from CWD looking for the directory name
    current = Path.cwd()
    while True:
        candidate = current / given
        if candidate.is_dir():
            return candidate
        parent = current.parent
        if parent == current:
            break
        current = parent
    raise FileNotFoundError(
        f"Partners directory '{given}' not found in {Path.cwd()} or any parent directory. "
        f"Run `imnot init` to create a new project, or pass --partners-dir explicitly."
    )


@click.group()
@click.version_option(package_name="imnot")
def cli() -> None:
    """imnot — stateful API mock server for integration testing."""


# ---------------------------------------------------------------------------
# imnot start
# ---------------------------------------------------------------------------


@cli.command()
@click.option(
    "--partners-dir",
    default=None,
    envvar="IMNOT_PARTNERS_DIR",
    help=f"Directory containing partner YAML definitions. [env: IMNOT_PARTNERS_DIR] [default: {DEFAULT_PARTNERS_DIR}]",
)
@click.option(
    "--db",
    default=None,
    envvar="IMNOT_DB_PATH",
    help=f"Path to the SQLite database file. [env: IMNOT_DB_PATH] [default: {DEFAULT_DB}]",
)
# Not IMNOT_HOST / IMNOT_PORT: Kubernetes injects IMNOT_PORT=tcp://… into every pod when a Service is named "imnot".
@click.option(
    "--host", default=None, envvar="IMNOT_BIND_HOST", help="Bind host. [env: IMNOT_BIND_HOST] [default: 127.0.0.1]"
)
@click.option(
    "--port", default=None, type=int, envvar="IMNOT_BIND_PORT", help="Bind port. [env: IMNOT_BIND_PORT] [default: 8000]"
)
@click.option(
    "--base-url",
    default=None,
    envvar="IMNOT_BASE_URL",
    help="Public URL of this server, used in pagination links and Postman collections. "
    "[env: IMNOT_BASE_URL] [default: http://localhost:8000]",
)
@click.option(
    "--instance-name",
    default=None,
    envvar="IMNOT_INSTANCE_NAME",
    help="A short name for this server (a team, an environment), shown in the admin UI, /healthz and the "
    "startup summary. [env: IMNOT_INSTANCE_NAME]",
)
@click.option("--reload", is_flag=True, default=False, help="Enable auto-reload (development only).")
@click.option(
    "--stateless",
    is_flag=True,
    default=False,
    envvar="IMNOT_STATELESS",
    help="Write nothing to disk: in-memory database (ignores --db), logs to stdout only, no pid file, "
    "no imnot.toml; partners changed through the admin API or the UI live in memory. A restart starts clean. "
    "[env: IMNOT_STATELESS]",
)
@click.option(
    "--strict",
    is_flag=True,
    default=False,
    envvar="IMNOT_STRICT",
    help="Exit with an error unless every partner passes `imnot validate` (and there is at least one). "
    "[env: IMNOT_STRICT]",
)
@click.option(
    "--callback-allowed-hosts",
    default=None,
    envvar="IMNOT_CALLBACK_ALLOWED_HOSTS",
    help="Comma-separated host names, *.suffixes and CIDRs that callback deliveries may go to; "
    "anything else gets a 422. Link-local and cloud metadata addresses are always refused. "
    "[env: IMNOT_CALLBACK_ALLOWED_HOSTS]",
)
@click.option(
    "--require-admin-key",
    is_flag=True,
    default=False,
    envvar="IMNOT_REQUIRE_ADMIN_KEY",
    help="Exit with an error when no admin key is set, so a shared deployment never starts with an open "
    "admin API. [env: IMNOT_REQUIRE_ADMIN_KEY]",
)
@click.option(
    "--admin-key",
    default=None,
    envvar="IMNOT_ADMIN_KEY",
    help="Bearer token required for all /imnot/admin/* endpoints. "
    "Also readable from IMNOT_ADMIN_KEY env var. Omit for open access (local dev only).",
)
def start(
    partners_dir: str | None,
    db: str | None,
    host: str | None,
    port: int | None,
    base_url: str | None,
    instance_name: str | None,
    reload: bool,
    stateless: bool,
    strict: bool,
    callback_allowed_hosts: str | None,
    require_admin_key: bool,
    admin_key: str | None,
) -> None:
    """Start the mock server and load partner definitions."""
    if require_admin_key and not admin_key:
        # Before anything is created or written: this is a deployment mistake, not a degraded mode.
        click.echo("--require-admin-key: no admin key set (IMNOT_ADMIN_KEY), refusing to start.", err=True)
        sys.exit(1)
    try:
        CallbackPolicy.parse(callback_allowed_hosts)
    except ValueError as exc:
        raise click.UsageError(f"--callback-allowed-hosts: {exc}") from exc
    instance_name = (instance_name or "").strip() or None
    if instance_name and len(instance_name) > _INSTANCE_NAME_MAX:
        raise click.UsageError(f"--instance-name is too long (max {_INSTANCE_NAME_MAX} characters).")
    if stateless and reload:
        raise click.UsageError("--stateless cannot be combined with --reload (a development mode that writes files).")

    # Resolve db_path early so _resolve_config can find imnot.toml co-located with the
    # DB (e.g. /app/data/imnot.toml) before we know the full config.
    early_db_path = Path(db) if db else Path(DEFAULT_DB)
    config_path = _resolve_config(db_path=None if stateless else early_db_path)
    config = _load_config(config_path)

    effective_db = db or config.server.db
    effective_host = host or config.server.host
    effective_port = port if port is not None else config.server.port
    effective_partners_dir = partners_dir or config.server.partners_dir
    effective_base_url = base_url or config.server.base_url

    # Stateless: one in-memory database for the life of the process; --db is ignored.
    db_path = Path(":memory:") if stateless else Path(effective_db)

    # Configure logging before anything else so all subsequent events are captured.
    # Resolve relative log_dir against db_path.parent (guaranteed writable in any
    # deployment) rather than CWD, which is read-only in the official Docker image.
    log_dir: Path | None = None
    if not stateless:
        log_dir = Path(config.logging.log_dir)
        if not log_dir.is_absolute():
            log_dir = (db_path.parent / log_dir).resolve()
    try:
        configure_logging(config.logging, log_dir)
    except OSError as exc:
        click.echo(
            f"Cannot write logs to {log_dir}: {exc}\n"
            f"Make the data directory writable for uid {os.getuid()}, or start with --stateless to write no files.",
            err=True,
        )
        raise SystemExit(1)
    cli_log = logging.getLogger("imnot.cli")
    # With JSON logs stdout must be JSON only: the human summary and warnings below are skipped, since every
    # one of them is also logged. (Fatal errors before logging is set up are still printed as text.)
    json_logs = config.logging.format == "json"
    say = (lambda *args, **kwargs: None) if json_logs else click.echo

    # Auto-write imnot.toml co-located with the DB (guaranteed writable directory).
    if config_path is None and not stateless:
        toml_path = db_path.parent / "imnot.toml"
        if not toml_path.exists():
            toml_path.write_text(_IMNOT_TOML_TEMPLATE, encoding="utf-8")
            cli_log.info("Created imnot.toml with default configuration at %s", toml_path)

    # Resolve partners dir. If missing, start with zero partners (not a fatal error).
    try:
        resolved_partners_dir: Path | None = _resolve_partners_dir(effective_partners_dir)
    except FileNotFoundError:
        resolved_partners_dir = None
        # First use: a plain `imnot start` with nothing around creates partners/ next to the database,
        # like imnot.toml above, so the UI's "Create your first partner" and "Load examples" can write.
        # Not when the directory was named explicitly (a typo must stay visible), not in stateless
        # mode (nothing is written) and not under --strict (a missing directory is an error there).
        if partners_dir is None and effective_partners_dir == DEFAULT_PARTNERS_DIR and not stateless and not strict:
            candidate = db_path.parent / DEFAULT_PARTNERS_DIR
            try:
                existed = candidate.is_dir()
                candidate.mkdir(exist_ok=True)
                resolved_partners_dir = candidate.resolve()
                verb = "using" if existed else "created"
                cli_log.info("Partners directory next to the database: %s %s", verb, resolved_partners_dir)
                if not existed:
                    say(f"No partners directory found: created {resolved_partners_dir}")
            except OSError as exc:
                cli_log.warning("Could not create %s: %s", candidate, exc)
    if resolved_partners_dir is None:
        say(
            "Warning: No partners directory found — server starting with zero partners.\n"
            "Run `imnot init` to create example partners, or use `imnot generate` / "
            "POST /imnot/admin/partners to add your own.",
            err=True,
        )
        cli_log.warning("No partners directory found — starting with zero partners")

    if strict:
        _exit_unless_partners_are_valid(resolved_partners_dir, cli_log if json_logs else None)

    effective_admin_key = admin_key or None
    # No pid file in stateless mode: nothing is written, and `imnot stop` is not how a container stops.
    pid_path = None if stateless else db_path.with_suffix(".pid")

    if not effective_admin_key and not _is_loopback_host(effective_host):
        _warn = (
            f"WARNING: imnot is binding to {effective_host} (not only this machine) with no IMNOT_ADMIN_KEY set. "
            "Admin endpoints are unauthenticated and reachable from the network. "
            "Set IMNOT_ADMIN_KEY or bind to 127.0.0.1 for non-local deployments."
        )
        say(_warn, err=True)
        cli_log.warning("Binding to %s with no IMNOT_ADMIN_KEY — admin endpoints are unauthenticated", effective_host)
    if effective_admin_key and len(effective_admin_key) < _ADMIN_KEY_MIN_LENGTH:
        say(
            f"WARNING: the admin key is shorter than {_ADMIN_KEY_MIN_LENGTH} characters and can be guessed. "
            "Use a long random one, e.g. `openssl rand -hex 32`.",
            err=True,
        )
        cli_log.warning("Admin key shorter than %d characters", _ADMIN_KEY_MIN_LENGTH)

    if not json_logs:
        click.echo(f"Starting imnot on http://{effective_host}:{effective_port}")
        if instance_name:
            click.echo(f"  Instance:  {instance_name}")
        _print_startup_summary(resolved_partners_dir, db_path, effective_host, effective_port, config.ui.enabled)
    cli_log.info(
        "Starting imnot host=%s port=%d db=%s partners_dir=%s admin_key=%s",
        effective_host,
        effective_port,
        db_path,
        resolved_partners_dir,
        "set" if effective_admin_key else "unset",
    )

    # Only in JSON mode: log_config=None would switch uvicorn's own logs off rather than keep its defaults.
    uvicorn_config = uvicorn_log_config(config.logging.format)
    # h11, not httptools: httptools drops the body of a request that offers HTTP/2 ("Upgrade: h2c"), which is
    # every POST of Java's own HttpClient. The limit is for the request line and headers.
    uvicorn_options: dict = {"http": "h11", "h11_max_incomplete_event_size": 256 * 1024}
    if uvicorn_config is not None:
        uvicorn_options["log_config"] = uvicorn_config

    if pid_path is not None:
        pid_path.write_text(str(os.getpid()))
    try:
        if reload:
            os.environ["IMNOT_PARTNERS_DIR"] = str(resolved_partners_dir) if resolved_partners_dir else ""
            os.environ["IMNOT_DB_PATH"] = str(db_path)
            # The factory runs in a fresh process: hand it the same imnot.toml this command resolved.
            resolved_config = config_path or db_path.parent / "imnot.toml"
            if resolved_config.exists():
                os.environ["IMNOT_CONFIG_PATH"] = str(resolved_config.resolve())
            if effective_admin_key:
                os.environ["IMNOT_ADMIN_KEY"] = effective_admin_key
            if base_url:
                os.environ["IMNOT_BASE_URL"] = base_url
            if instance_name:
                os.environ["IMNOT_INSTANCE_NAME"] = instance_name
            if callback_allowed_hosts:
                os.environ["IMNOT_CALLBACK_ALLOWED_HOSTS"] = callback_allowed_hosts
            uvicorn.run(
                "imnot.api.server:create_app_from_env",
                host=effective_host,
                port=effective_port,
                reload=True,
                reload_includes=["*.yaml"],
                factory=True,
                **uvicorn_options,
            )
        else:
            app = create_app(
                partners_dir=resolved_partners_dir,
                db_path=db_path,
                admin_key=effective_admin_key,
                base_url=effective_base_url,
                default_limit=config.pagination.default_limit,
                ui_config=config.ui,
                stateless=stateless,
                instance_name=instance_name,
                callback_allowed_hosts=callback_allowed_hosts,
                metrics_enabled=config.metrics.enabled,
                max_request_bytes=config.limits.max_request_bytes,
            )
            uvicorn.run(app, host=effective_host, port=effective_port, **uvicorn_options)
    finally:
        if pid_path is not None and pid_path.exists():
            pid_path.unlink()
        cli_log.info("imnot stopped")


# ---------------------------------------------------------------------------
# imnot stop
# ---------------------------------------------------------------------------

_DEFAULT_PID = "imnot.pid"
_STOP_POLL_INTERVAL = 0.1


@cli.command()
@click.option(
    "--pid-file",
    default=_DEFAULT_PID,
    show_default=True,
    help="Path to the PID file written by `imnot start`.",
)
def stop(pid_file: str) -> None:
    """Stop a running imnot server."""
    cli_log = _setup_logging()
    stop_timeout = _load_config(_resolve_config()).server.stop_timeout_seconds

    try:
        pid_path = _resolve_pid(pid_file)
    except FileNotFoundError as exc:
        click.echo(str(exc), err=True)
        raise SystemExit(1)

    try:
        pid = int(pid_path.read_text().strip())
    except (ValueError, OSError) as exc:
        click.echo(f"Could not read PID file '{pid_path}': {exc}", err=True)
        raise SystemExit(1)

    # Check whether the process is still alive (signal 0 probes without killing).
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        click.echo(f"Process {pid} is not running (stale PID file). Cleaning up.")
        pid_path.unlink(missing_ok=True)
        return
    except PermissionError:
        click.echo(f"No permission to signal process {pid}.", err=True)
        raise SystemExit(1)

    cli_log.info("Sending SIGTERM to pid %d", pid)
    os.kill(pid, signal.SIGTERM)

    deadline = time.monotonic() + stop_timeout
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            pid_path.unlink(missing_ok=True)
            cli_log.info("imnot stopped (pid %d)", pid)
            click.echo(f"imnot stopped (pid {pid}).")
            return
        time.sleep(_STOP_POLL_INTERVAL)

    cli_log.warning("Process %d did not exit within %gs", pid, stop_timeout)
    click.echo(
        f"Process {pid} did not exit within {stop_timeout:.0f}s. Run `kill -9 {pid}` to force-stop it.",
        err=True,
    )
    raise SystemExit(1)


# ---------------------------------------------------------------------------
# imnot init
# ---------------------------------------------------------------------------


@cli.command()
@click.option(
    "--dir",
    "target_dir",
    default=".",
    show_default=True,
    help="Directory to initialise. Created if it does not exist.",
)
@click.option(
    "--empty",
    is_flag=True,
    default=False,
    help="Create the project without the example partners (an empty partners/ directory).",
)
def init(target_dir: str, empty: bool) -> None:
    """Scaffold a new imnot project with example partner definitions (or none, with --empty)."""
    target = Path(target_dir).resolve()
    partners_dir = target / "partners"

    if partners_dir.exists():
        click.echo(
            f"partners/ already exists in {target} — nothing written.\n"
            f"To add a partner, use `imnot generate --file <yaml>`.",
            err=True,
        )
        raise SystemExit(1)

    target.mkdir(parents=True, exist_ok=True)
    cli_log = _setup_logging(target)

    partners_dir.mkdir()
    written: list[tuple[Path, str]] = []
    for partner_name, patterns in [] if empty else EXAMPLE_PARTNERS:
        for i, path in enumerate(write_example_partner(partner_name, partners_dir)):
            written.append((path.relative_to(target), patterns if i == 0 else "example payload"))

    toml_path = target / "imnot.toml"
    if not toml_path.exists():
        toml_path.write_text(_IMNOT_TOML_TEMPLATE, encoding="utf-8")

    cli_log.info("Initialized imnot project in %s%s", target, " (no example partners)" if empty else "")
    click.echo(f"Initialized imnot project in {target}\n")
    for path, patterns in written:
        click.echo(f"  {path}   ({patterns})")
    if empty:
        click.echo("  partners/   (empty)")
    click.echo("  imnot.toml")
    click.echo()
    if empty:
        click.echo(
            "Run `imnot start` and open the admin UI to create your first partner,\n"
            "or add one with `imnot generate --file <yaml>`."
        )
    else:
        click.echo("Run `imnot start` to launch the mock server.")


# ---------------------------------------------------------------------------
# imnot status
# ---------------------------------------------------------------------------


@cli.command()
@click.option("--db", default=str(DEFAULT_DB), show_default=True, help="Path to the SQLite database file.")
def status(db: str) -> None:
    """Show active sessions in the store."""
    store = _open_store(db)
    sessions = store.list_sessions()
    store.close()

    if not sessions:
        click.echo("No active sessions.")
        return

    click.echo(f"{'SESSION ID':<38} {'PARTNER':<12} {'DATAPOINT':<16} {'CREATED AT'}")
    click.echo("-" * 90)
    for s in sessions:
        click.echo(f"{s['session_id']:<38} {s['partner']:<12} {s['datapoint']:<16} {s['created_at']}")


# ---------------------------------------------------------------------------
# imnot validate / routes
# ---------------------------------------------------------------------------


@cli.command()
@click.option(
    "--partners-dir",
    default=str(DEFAULT_PARTNERS_DIR),
    show_default=True,
    help="Directory containing partner YAML definitions.",
)
def validate(partners_dir: str) -> None:
    """Check every partner.yaml strictly: schema errors, unknown keys, payload files and route conflicts.

    Exits 1 if anything is wrong, or if the directory has content but no <partner>/partner.yaml
    (a wrong layout). A completely empty directory passes: zero partners is a valid project.
    `imnot start` is more lenient (it only warns about unknown keys) unless it runs with `--strict`.
    """
    try:
        resolved = _resolve_partners_dir(partners_dir)
    except FileNotFoundError as exc:
        click.echo(str(exc), err=True)
        raise SystemExit(1)

    if not _report_partner_checks(resolved):
        raise SystemExit(1)


def _check_partners(partners_dir: Path) -> list[tuple[str, int, list[str]]]:
    """Check every partner.yaml strictly. Returns ``(label, datapoint count, problems)`` per file."""
    results: list[tuple[str, int, list[str]]] = []
    seen_routes: dict[tuple[str, str], str] = {}
    for yaml_path in sorted(partners_dir.glob("*/partner.yaml")):
        label = str(yaml_path.relative_to(partners_dir))
        try:
            partner = parse_partner_yaml(yaml_path.read_text(), yaml_path, strict=True)
        except (yaml.YAMLError, ValueError) as exc:
            results.append((label, 0, str(exc).split("; ")))
            continue
        problems = []
        _, payload_problems = load_payload_files(partner, yaml_path.parent / "payloads")
        problems.extend(payload_problems)
        for dp in partner.datapoints:
            for ep in dp.endpoints:
                owner = f"{partner.partner}/{dp.name}"
                other = seen_routes.setdefault((ep.method, ep.route), owner)
                first = seen_routes.setdefault((ep.method, ep.path), owner)
                if ep.variant is None or first.split("/", 1)[0] != partner.partner:
                    other = first  # endpoints with `match:` share a path, but only inside one partner
                if other != owner:
                    problems.append(f"Route conflict: {ep.method} {ep.route} is already defined by '{other}'")
        results.append((label, len(partner.datapoints), problems))
    return results


def _report_partner_checks(partners_dir: Path, log: logging.Logger | None = None) -> bool:
    """Print one OK/FAIL line per partner file. False if any has problems.

    No partner.yaml at all: fine when the directory is completely empty (an instance that starts
    with no partners and gets them from the UI), a failure when it holds anything else, because
    then the partners are there but in the wrong layout.

    With *log* (``start --strict`` with JSON logs) the same lines are logged instead of printed,
    so stdout stays JSON only.
    """

    def out(text: str, *, error: bool = False, styled: str | None = None) -> None:
        if log is not None:
            log.log(logging.ERROR if error else logging.INFO, "%s", text.strip())
        else:
            click.echo(styled or text, err=error and styled is None)

    results = _check_partners(partners_dir)
    if not results:
        # Dotfiles (.gitkeep, the ..data of a mounted ConfigMap) are not a layout mistake.
        if not any(not entry.name.startswith(".") for entry in partners_dir.iterdir()):
            out(f"No partners: {partners_dir} is empty. Nothing to check.")
            return True
        out(
            f"No partner.yaml files found in {partners_dir}. Expected {partners_dir.name}/<partner>/partner.yaml.",
            error=True,
        )
        return False
    for label, datapoints, problems in results:
        if problems:
            out(f"FAIL  {label}", error=True, styled=f"{click.style('FAIL', fg='red')}  {label}")
            for problem in problems:
                out(f"FAIL  {label}: {problem}", error=True, styled=f"      {problem}")
        else:
            ok = f"{label}  ({datapoints} datapoint(s))"
            out(f"OK    {ok}", styled=f"{click.style('OK', fg='green')}    {ok}")
    failed = sum(1 for _, _, problems in results if problems)
    if failed:
        out(f"\n{failed} of {len(results)} partner file(s) have problems.", error=True)
    return not failed


def _exit_unless_partners_are_valid(partners_dir: Path | None, log: logging.Logger | None = None) -> None:
    """`imnot start --strict`: the same bar as `imnot validate`, so a broken partner stops the rollout.

    With *log* (JSON logs) the report and the refusal are logged instead of printed.
    """
    console: logging.Handler | None = None
    if log is not None and not any(
        isinstance(h, logging.StreamHandler) and not isinstance(h, logging.FileHandler) for h in log.handlers
    ):
        # Classic mode with [logging] stdout = false logs to files only: a pod that refuses to start must
        # still say why on its console (kubectl logs). Errors only, as JSON on stderr, during the check only.
        console = logging.StreamHandler(sys.stderr)
        console.setFormatter(JsonFormatter())
        console.setLevel(logging.ERROR)
        log.addHandler(console)
    refuse = (lambda msg: log.error("%s", msg)) if log is not None else (lambda msg: click.echo(msg, err=True))
    try:
        if partners_dir is None:
            refuse("--strict: no partners directory found, refusing to start.")
            raise SystemExit(1)
        if not _report_partner_checks(partners_dir, log):
            refuse("--strict: refusing to start. Fix the problems above (`imnot validate` shows them too).")
            raise SystemExit(1)
    finally:
        if console is not None and log is not None:
            log.removeHandler(console)


@cli.command()
@click.option(
    "--partners-dir",
    default=str(DEFAULT_PARTNERS_DIR),
    show_default=True,
    help="Directory containing partner YAML definitions.",
)
def routes(partners_dir: str) -> None:
    """List all consumer and admin endpoints for loaded partners."""
    _setup_logging()
    try:
        resolved = _resolve_partners_dir(partners_dir)
    except FileNotFoundError as exc:
        click.echo(str(exc), err=True)
        raise SystemExit(1)
    partners = load_partners(resolved)
    if not partners:
        click.echo("No partners loaded.")
        return

    for partner in partners:
        click.echo(f"\n{click.style(partner.partner.upper(), bold=True)}  {partner.description}")
        click.echo()

        click.echo(f"  {'CONSUMER ENDPOINTS':}")
        for dp in partner.datapoints:
            for ep in dp.endpoints:
                click.echo(f"    {ep.method:<7} {ep.route}  [{dp.pattern}]")

        payload_dps = [dp for dp in partner.datapoints if dp.pattern in PAYLOAD_PATTERNS]
        if payload_dps:
            click.echo()
            click.echo(f"  {'ADMIN ENDPOINTS':}")
            for dp in payload_dps:
                base = f"/imnot/admin/{partner.partner}/{dp.name}/payload"
                click.echo(f"    {'POST':<7} {base}")
                click.echo(f"    {'GET':<7} {base}")
                click.echo(f"    {'POST':<7} {base}/session")
                click.echo(f"    {'GET':<7} {base}/session/{{session_id}}")
                if dp.pattern == "callback":
                    retrigger = f"/imnot/admin/{partner.partner}/{dp.name}/callback/{{request_id}}/retrigger"
                    click.echo(f"    {'POST':<7} {retrigger}")
                    click.echo(f"    {'POST':<7} /imnot/admin/{partner.partner}/{dp.name}/callback/fire")

    click.echo()
    click.echo("  INFRA ENDPOINTS")
    click.echo(f"    {'GET':<7} /imnot/admin/partners")
    click.echo(f"    {'POST':<7} /imnot/admin/partners")
    click.echo(f"    {'GET':<7} /imnot/admin/sessions")
    click.echo(f"    {'POST':<7} /imnot/admin/reload")
    click.echo(f"    {'GET':<7} /imnot/admin/ui")


# ---------------------------------------------------------------------------
# imnot generate
# ---------------------------------------------------------------------------


def _fail(msg: str, json_output: bool, code: int) -> None:
    if json_output:
        click.echo(json.dumps({"status": "error", "error": msg}))
    else:
        click.echo(msg, err=True)
    raise SystemExit(code)


@cli.command()
@click.option(
    "--file",
    "file_path",
    required=True,
    help="Path to partner.yaml to validate and register. Use '-' to read from stdin.",
)
@click.option(
    "--partners-dir",
    default=str(DEFAULT_PARTNERS_DIR),
    show_default=True,
    help="Directory containing partner YAML definitions.",
)
@click.option("--dry-run", is_flag=True, default=False, help="Validate only — print what would happen, write nothing.")
@click.option("--json", "json_output", is_flag=True, default=False, help="Output result as JSON.")
@click.option("--force", is_flag=True, default=False, help="Overwrite existing partner.yaml if it already exists.")
def generate(file_path: str, partners_dir: str, dry_run: bool, json_output: bool, force: bool) -> None:
    """Validate and register a partner YAML definition."""
    cli_log = _setup_logging()
    try:
        resolved_partners_dir = _resolve_partners_dir(partners_dir)
    except FileNotFoundError as exc:
        _fail(str(exc), json_output, 3)

    if file_path == "-":
        raw = sys.stdin.read()
    else:
        try:
            raw = Path(file_path).read_text()
        except OSError as exc:
            _fail(str(exc), json_output, 1)

    try:
        result = register_partner(raw, resolved_partners_dir, force=force, dry_run=dry_run)
    except (yaml.YAMLError, ValueError) as exc:
        _fail(str(exc), json_output, 1)
    except FileExistsError as exc:
        _fail(str(exc), json_output, 2)

    partner = result.partner
    cli_log.info("generate partner=%s dry_run=%s created=%s", partner.partner, dry_run, result.created)
    payload_dps = [dp for dp in partner.datapoints if dp.pattern in PAYLOAD_PATTERNS]
    payload_dp_names = {dp.name for dp in payload_dps}

    if json_output:
        click.echo(
            json.dumps(
                {
                    "status": "ok",
                    "partner": partner.partner,
                    "description": partner.description,
                    "directory": f"partners/{partner.partner}",
                    "file": f"partners/{partner.partner}/partner.yaml",
                    "created": result.created,
                    "datapoints": [
                        {
                            "name": dp.name,
                            "pattern": dp.pattern,
                            "endpoints": [{"method": ep.method, "path": ep.path} for ep in dp.endpoints],
                            "admin_routes": dp.name in payload_dp_names,
                        }
                        for dp in partner.datapoints
                    ],
                },
                indent=2,
            )
        )
        return

    if dry_run:
        dir_note, file_note = "(dry run)", "(dry run)"
    elif not result.created:
        dir_note, file_note = "(exists)", "(overwritten)"
    else:
        dir_note, file_note = "(created)", "(written)"

    click.echo(f"Partner:     {partner.partner}")
    click.echo(f"Description: {partner.description}")
    click.echo(f"Directory:   partners/{partner.partner}/ {dir_note}")
    click.echo(f"File:        partners/{partner.partner}/partner.yaml {file_note}")
    click.echo()
    click.echo("Consumer endpoints:")
    for dp in partner.datapoints:
        for ep in dp.endpoints:
            tag = dp.pattern if ep.step is None else f"{dp.pattern} step {ep.step}"
            click.echo(f"  {ep.method:<7} {ep.route:<45} [{tag}]")

    if payload_dps:
        click.echo()
        click.echo("Admin endpoints:")
        for dp in payload_dps:
            base = f"/imnot/admin/{partner.partner}/{dp.name}/payload"
            click.echo(f"  {'POST':<7} {base}")
            click.echo(f"  {'GET':<7} {base}")
            click.echo(f"  {'POST':<7} {base}/session")
            click.echo(f"  {'GET':<7} {base}/session/{{session_id}}")
            if dp.pattern == "callback":
                retrigger = f"/imnot/admin/{partner.partner}/{dp.name}/callback/{{request_id}}/retrigger"
                click.echo(f"  {'POST':<7} {retrigger}")
                click.echo(f"  {'POST':<7} /imnot/admin/{partner.partner}/{dp.name}/callback/fire")

    click.echo()
    if dry_run:
        click.echo("Dry run — no files written.")
    else:
        click.echo("Run `imnot start` or call POST /imnot/admin/reload to activate.")


# ---------------------------------------------------------------------------
# imnot import
# ---------------------------------------------------------------------------


@cli.group("import")
def import_() -> None:
    """Create a partner from a description of its API."""


@import_.command("openapi")
@click.argument("spec")
@click.option("--partner", default=None, help="Name of the partner. Default: from the document's title.")
@click.option(
    "--only",
    multiple=True,
    metavar="PATTERN",
    help="Import only the operations whose path, operationId or tag matches, e.g. '/reservations*'. Repeatable.",
)
@click.option("--base-path", default=None, help="Path before every route, instead of the document's (e.g. /v1).")
@click.option(
    "--validate", is_flag=True, default=False, help="Make the mock reject requests that do not follow the document."
)
@click.option(
    "--partners-dir",
    default=str(DEFAULT_PARTNERS_DIR),
    show_default=True,
    help="Directory to write the partner to. Created if it does not exist.",
)
@click.option("--dry-run", is_flag=True, default=False, help="Print the partner.yaml, write nothing.")
@click.option("--force", is_flag=True, default=False, help="Overwrite the partner if it already exists.")
def import_openapi(
    spec: str,
    partner: str | None,
    only: tuple[str, ...],
    base_path: str | None,
    validate: bool,
    partners_dir: str,
    dry_run: bool,
    force: bool,
) -> None:
    """Create a partner from an OpenAPI 3 or Swagger 2 document (SPEC: a file or URL, JSON or YAML)."""
    try:
        text, source = _read_spec(spec)
        found = convert(parse_document(text), partner, source=source, base_path=base_path, only=only, validate=validate)
        target = _project_partners_dir(partners_dir)
        result = register_partner(found.yaml_text, target, force=force, dry_run=dry_run)
    except FileExistsError as exc:
        _fail(str(exc), False, 2)
    except (OSError, ValueError, yaml.YAMLError, httpx.HTTPError) as exc:
        _fail(f"{spec}: {exc}", False, 1)

    if dry_run:
        click.echo(found.yaml_text, nl=False)
    else:
        write_payloads(result.dest_file.parent, found.payloads)
    datapoints = result.partner.datapoints
    patterns = Counter(dp.pattern for dp in datapoints)
    click.echo(
        f"{found.partner}: {sum(len(dp.endpoints) for dp in datapoints)} endpoint(s) in {len(datapoints)} "
        f"datapoint(s) ({', '.join(f'{n} {name}' for name, n in patterns.most_common())})",
        err=dry_run,
    )
    for note in found.notes:
        click.echo(f"  note: {note}", err=dry_run)
    if not dry_run:
        click.echo(f"Written to {result.dest_file.parent}. Check it, then run `imnot start`.")


def _read_spec(spec: str) -> tuple[str, Path | None]:
    if spec.startswith(("http://", "https://")):
        response = httpx.get(spec, follow_redirects=True, timeout=30)
        response.raise_for_status()
        return response.text, None
    path = Path(spec)
    return path.read_text(encoding="utf-8"), path


def _project_partners_dir(given: str) -> Path:
    """Like ``_resolve_partners_dir``, for a command that may be the first one run in a project."""
    try:
        return _resolve_partners_dir(given)
    except FileNotFoundError:
        return Path(given)


# ---------------------------------------------------------------------------
# imnot export
# ---------------------------------------------------------------------------


@cli.group()
def export() -> None:
    """Export imnot configuration to external formats."""


@export.command("postman")
@click.option(
    "--out",
    default="imnot-collection.json",
    show_default=True,
    help="Output file path.",
)
@click.option(
    "--partners-dir",
    default=str(DEFAULT_PARTNERS_DIR),
    show_default=True,
    help="Directory containing partner YAML definitions.",
)
@click.option(
    "--partner",
    "selected_partners",
    multiple=True,
    metavar="NAME",
    help="Include only this partner (repeatable). Omit to include all.",
)
def export_postman(out: str, partners_dir: str, selected_partners: tuple[str, ...]) -> None:
    """Generate a Postman collection v2.1 JSON file from loaded partner definitions."""
    cli_log = _setup_logging()
    try:
        resolved = _resolve_partners_dir(partners_dir)
    except FileNotFoundError as exc:
        click.echo(str(exc), err=True)
        raise SystemExit(1)

    partners = load_partners(resolved)
    if not partners:
        click.echo("No partners loaded — nothing to export.", err=True)
        raise SystemExit(1)

    if selected_partners:
        available = {p.partner for p in partners}
        unknown = [name for name in selected_partners if name not in available]
        if unknown:
            click.echo(
                f"Unknown partner(s): {', '.join(unknown)}. Available: {', '.join(sorted(available))}",
                err=True,
            )
            raise SystemExit(1)
        partners = [p for p in partners if p.partner in set(selected_partners)]

    base_url = _load_config(_resolve_config()).server.base_url
    collection = build_postman_collection(partners, base_url=base_url)
    out_path = Path(out)
    out_path.write_text(json.dumps(collection, indent=2))

    stats = collection_stats(partners)
    cli_log.info("export postman out=%s partners=%d", out_path, stats["partners"])
    click.echo(f"Collection written to {out_path}")
    click.echo(f"  Partners : {stats['partners']} ({', '.join(stats['partner_names'])})")
    click.echo(
        f"  Requests : {stats['total_requests']}"
        f" ({stats['consumer_requests']} consumer, {stats['admin_requests']} admin)"
    )


# ---------------------------------------------------------------------------
# imnot payload
# ---------------------------------------------------------------------------


@cli.group()
def payload() -> None:
    """Inspect and upload datapoint payloads."""


@payload.command("get")
@click.argument("partner")
@click.argument("datapoint")
@click.option("--db", default=str(DEFAULT_DB), show_default=True, help="Path to the SQLite database file.")
def payload_get(partner: str, datapoint: str, db: str) -> None:
    """Print the current global payload for PARTNER/DATAPOINT."""
    store = _open_store(db)
    result = store.get_global_payload(partner, datapoint)
    store.close()

    if result is None:
        click.echo(f"No global payload set for {partner}/{datapoint}.")
        raise SystemExit(1)

    click.echo(f"Partner:    {partner}")
    click.echo(f"Datapoint:  {datapoint}")
    click.echo(f"Updated at: {result['updated_at']}")
    click.echo()
    click.echo(result["payload"] if is_xml(result["payload"]) else json.dumps(result["payload"], indent=2))


@payload.command("set")
@click.argument("partner")
@click.argument("datapoint")
@click.argument("file", type=click.Path(exists=True, dir_okay=False))
@click.option("--db", default=str(DEFAULT_DB), show_default=True, help="Path to the SQLite database file.")
def payload_set(partner: str, datapoint: str, file: str, db: str) -> None:
    """Upload a global payload for PARTNER/DATAPOINT from a JSON or XML FILE."""
    try:
        data = parse_payload(Path(file).read_bytes())
    except ValueError as exc:
        click.echo(f"Invalid JSON in {file}: {exc}", err=True)
        raise SystemExit(1)

    store = _open_store(db)
    store.store_global_payload(partner, datapoint, data)
    store.close()

    click.echo(f"Global payload set for {partner}/{datapoint}.")


# ---------------------------------------------------------------------------
# imnot sessions
# ---------------------------------------------------------------------------


@cli.group()
def sessions() -> None:
    """Manage sessions."""


@sessions.command("clear")
@click.option("--db", default=str(DEFAULT_DB), show_default=True, help="Path to the SQLite database file.")
@click.confirmation_option(prompt="This will delete all sessions. Continue?")
def sessions_clear(db: str) -> None:
    """Delete all sessions from the store."""
    store = _open_store(db)
    count = store.clear_sessions()
    store.close()
    click.echo(f"Cleared {count} session(s).")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _resolve_db(given: str) -> Path:
    """Resolve the database file path.

    If *given* exists (absolute or relative to CWD), return it.
    Otherwise walk up the directory tree looking for the filename.
    Raises ``FileNotFoundError`` if nothing is found.
    """
    given_path = Path(given)
    if given_path.is_absolute():
        if given_path.exists():
            return given_path
        raise FileNotFoundError(f"Database '{given}' not found. Has the server been started yet?")
    if given_path.exists():
        return given_path.resolve()
    # Check the conventional data/ subdirectory before walking up — in Docker deployments
    # (e.g. /app as CWD, /app/data as the bind-mounted writable volume) the DB lives one
    # level down, not up.
    name = given_path.name
    data_candidate = Path.cwd() / "data" / name
    if data_candidate.exists():
        return data_candidate.resolve()
    # Walk up from CWD looking for the filename
    for directory in _project_dirs():
        candidate = directory / name
        if candidate.exists():
            return candidate
    raise FileNotFoundError(
        f"Database '{given}' not found in {Path.cwd()} or its parents up to the project root (imnot.toml). "
        "Has the server been started yet?"
    )


def _print_startup_summary(partners_dir: Path | None, db_path: Path, host: str, port: int, ui_enabled: bool) -> None:
    """What a user needs right after `imnot start`: where the UI is, what loaded, what is missing."""
    shown_host = "localhost" if host in ("127.0.0.1", "0.0.0.0") else host  # nosec B104 — display only
    if ui_enabled:
        click.echo(f"  Admin UI:  http://{shown_host}:{port}/imnot/admin/ui")
    if partners_dir is None:
        return
    yaml_files = sorted(partners_dir.glob("*/partner.yaml"))
    # This second load only feeds the summary; silence it so its warnings don't print twice
    # (the server's own load, right after, logs them).
    logging.disable(logging.CRITICAL)
    try:
        partners = load_partners(partners_dir)
    finally:
        logging.disable(logging.NOTSET)
    loaded_paths = {p.source_path.resolve() for p in partners}
    failed = [f.parent.name for f in yaml_files if f.resolve() not in loaded_paths]
    names = ", ".join(p.partner for p in partners) or "none"
    click.echo(f"  Partners:  {len(partners)} loaded ({names})")
    if failed:
        click.echo(click.style(f"  Skipped:   {', '.join(failed)} — run `imnot validate` for details", fg="yellow"))
    missing = _datapoints_without_payload(partners, db_path)
    if missing:
        click.echo(f"  No payload yet: {', '.join(missing)} — upload one or add payloads/<datapoint>.json")


def _datapoints_without_payload(partners: list, db_path: Path) -> list[str]:
    stored: set[tuple[str, str]] = set()
    if db_path.exists():
        import sqlite3

        try:
            with sqlite3.connect(f"file:{db_path}?mode=ro", uri=True) as conn:
                stored = {(r[0], r[1]) for r in conn.execute("SELECT partner, datapoint FROM global_payloads")}
        except sqlite3.Error:
            return []
    return [
        f"{p.partner}/{dp.name}"
        for p in partners
        for dp in p.datapoints
        if dp.pattern in PAYLOAD_PATTERNS and dp.name not in p.seed_payloads and (p.partner, dp.name) not in stored
    ]


def _project_dirs() -> list[Path]:
    """CWD and its parents, stopping at the first one that holds imnot.toml (the project root).

    Without the stop, a new project inside another one silently used the outer project's
    imnot.db. With no imnot.toml anywhere, every parent up to / is searched, as before.
    """
    dirs: list[Path] = []
    current = Path.cwd()
    while True:
        dirs.append(current)
        if (current / "imnot.toml").exists() or current.parent == current:
            return dirs
        current = current.parent


def _resolve_pid(given: str) -> Path:
    """Resolve the PID file path, walking up from CWD if needed."""
    given_path = Path(given)
    if given_path.is_absolute():
        if given_path.exists():
            return given_path
        raise FileNotFoundError(f"PID file '{given}' not found. Is the server running?")
    if given_path.exists():
        return given_path.resolve()
    name = given_path.name
    for directory in _project_dirs():
        candidate = directory / name
        if candidate.exists():
            return candidate
    raise FileNotFoundError(
        f"PID file '{given}' not found in {Path.cwd()} or its parents up to the project root (imnot.toml). "
        "Is the server running?"
    )


def _open_store(db: str) -> SessionStore:
    try:
        db_path = _resolve_db(db)
    except FileNotFoundError as exc:
        click.echo(str(exc), err=True)
        raise SystemExit(1)
    store = SessionStore(db_path=db_path)
    store.init()
    return store
