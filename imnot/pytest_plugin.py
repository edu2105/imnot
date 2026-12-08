"""
pytest plugin: the ``imnot`` and ``imnot_session`` fixtures. See docs/pytest.md.

pytest loads this module (entry point ``pytest11``) in every environment where imnot is
installed, whether the project uses it or not. So it imports only the standard library and
pytest at the top; the client (httpx) is imported when a test first asks for a fixture, and
the server (FastAPI, uvicorn) only ever runs in a subprocess.
"""

from __future__ import annotations

import os
import socket
import subprocess  # nosec B404
import sys
import time
from collections.abc import Iterator
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from imnot.client import ImnotClient, ImnotSession

_POLL_SECONDS = 0.1
_LOG_TAIL_LINES = 30


def pytest_addoption(parser: pytest.Parser) -> None:
    group = parser.getgroup("imnot")
    group.addoption(
        "--imnot-url",
        default=None,
        help="Use an imnot server that is already running instead of starting one. [env: IMNOT_URL]",
    )
    parser.addini("imnot_partners_dir", "Partners directory, relative to the rootdir.", default="partners")
    parser.addini("imnot_startup_timeout", "Seconds to wait for the imnot server to start.", default="15")


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _log_tail(log_path: Path) -> str:
    lines = log_path.read_text(errors="replace").splitlines()[-_LOG_TAIL_LINES:]
    return "\n".join(lines) or "(no output)"


def _start_server(partners_dir: Path, cwd: Path, log_path: Path, timeout: float) -> tuple[subprocess.Popen, str]:
    """Start ``imnot start --stateless --strict`` on a free port and wait for /healthz."""
    from imnot.client import ImnotClient, ImnotError

    port = _free_port()
    url = f"http://127.0.0.1:{port}"
    command = [sys.executable, "-m", "imnot", "start", "--stateless", "--strict"]
    command += ["--host", "127.0.0.1", "--port", str(port), "--base-url", url, "--partners-dir", str(partners_dir)]
    # Every option is a flag: an IMNOT_ADMIN_KEY or IMNOT_STRICT from the developer's shell must not leak in.
    env = {k: v for k, v in os.environ.items() if not k.startswith("IMNOT_")}
    with log_path.open("wb") as log:  # a file, not a pipe: nobody reads a pipe, and a full one blocks the server
        process = subprocess.Popen(command, cwd=cwd, env=env, stdout=log, stderr=subprocess.STDOUT)  # nosec B603
    deadline = time.monotonic() + timeout
    try:
        with ImnotClient(url, timeout=1.0) as probe:
            while process.poll() is None and time.monotonic() < deadline:
                try:
                    probe.health()
                    return process, url
                except ImnotError:
                    time.sleep(_POLL_SECONDS)
    except BaseException:  # Ctrl-C while waiting, or anything unexpected: never leave the server behind
        _stop_server(process)
        raise
    reason = f"exited with code {process.returncode}" if process.poll() is not None else f"not ready in {timeout:g} s"
    _stop_server(process)
    raise RuntimeError(f"imnot did not start ({reason}).\n$ {' '.join(command)}\n{_log_tail(log_path)}")


def _stop_server(process: subprocess.Popen) -> None:
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


@pytest.fixture(scope="session")
def imnot(request: pytest.FixtureRequest, tmp_path_factory: pytest.TempPathFactory) -> Iterator[ImnotClient]:
    """An ``ImnotClient`` for a server started for this test run (or the one at ``--imnot-url``)."""
    from imnot.client import ImnotClient, ImnotError

    config = request.config
    url = config.getoption("imnot_url") or os.environ.get("IMNOT_URL")
    if url:
        client = ImnotClient(url, admin_key=os.environ.get("IMNOT_ADMIN_KEY"))
        error = None
        try:
            client.health()
        except ImnotError as exc:
            error = f"imnot: no server answering at {url} (--imnot-url / IMNOT_URL): {exc}"
        if error:
            client.close()
            pytest.fail(error, pytrace=False)
        yield client
        client.close()
        return

    partners_dir = config.rootpath / config.getini("imnot_partners_dir")
    if not partners_dir.is_dir():
        pytest.fail(
            f"imnot: partners directory not found: {partners_dir}\n"
            "Create it (`imnot init`), set `imnot_partners_dir` in your pytest configuration "
            "(relative to the rootdir), or point at a running server with --imnot-url.",
            pytrace=False,
        )
    timeout = float(config.getini("imnot_startup_timeout"))
    log_path = tmp_path_factory.mktemp("imnot") / "server.log"
    for _attempt in range(2):
        try:
            process, url = _start_server(partners_dir, config.rootpath, log_path, timeout)
            error = None
            break
        except RuntimeError as exc:
            error = str(exc)
            # Try once more only when the free port was taken between picking it and binding it.
            if "address already in use" not in error.lower():
                break
    if error:
        pytest.fail(error, pytrace=False)
    client = ImnotClient(url)
    try:
        yield client
    finally:
        _stop_server(process)
        client.close()


@pytest.fixture
def imnot_session(imnot: ImnotClient) -> Iterator[ImnotSession]:
    """A fresh imnot session per test: ``url``, ``headers``, ``set_payload()``, ``requests()``."""
    session = imnot.session()
    yield session
    session.delete()
