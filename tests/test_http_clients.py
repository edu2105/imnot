"""Requests that TestClient cannot make: what other HTTP clients put on the wire, against a real `imnot start`."""

import json
import socket
from pathlib import Path

import pytest

from imnot.pytest_plugin import _start_server

RECIPES = Path(__file__).parent.parent / "docs" / "recipes"


@pytest.fixture(scope="module")
def address(tmp_path_factory):
    folder = tmp_path_factory.mktemp("server")
    process, url = _start_server(RECIPES / "partners", folder, folder / "log.txt", 15)
    yield "127.0.0.1", int(url.rsplit(":", 1)[1])
    process.terminate()
    process.wait(10)


def _read(sock) -> tuple[int, bytes]:
    data = sock.makefile("rb")
    status = int(data.readline().split()[1])
    length = 0
    while (line := data.readline().strip()) != b"":
        name, _, value = line.partition(b":")
        if name.lower() == b"content-length":
            length = int(value)
    return status, data.read(length)


def test_a_post_that_offers_http2_keeps_its_body(address):
    """Java's HttpClient sends these headers, and the body in a packet of its own."""
    body = json.dumps({"rooms": 3}).encode()
    head = (
        "POST /imnot/admin/flakyco/availability/payload HTTP/1.1\r\nHost: x\r\n"
        "Connection: Upgrade, HTTP2-Settings\r\nUpgrade: h2c\r\nHTTP2-Settings: AAEAAEAAAAIAAAAAAAMAAAAA\r\n"
        f"Content-Type: application/json\r\nContent-Length: {len(body)}\r\n\r\n"
    ).encode()
    with socket.create_connection(address, timeout=10) as sock:
        sock.sendall(head)
        sock.sendall(body)
        assert _read(sock)[0] == 200
        sock.sendall(b"GET /imnot/admin/flakyco/availability/payload HTTP/1.1\r\nHost: x\r\n\r\n")  # same connection
        assert json.loads(_read(sock)[1])["payload"] == {"rooms": 3}


def test_long_urls_are_accepted(address):
    with socket.create_connection(address, timeout=10) as sock:
        sock.sendall(b"GET /healthz?cursor=" + b"a" * 200_000 + b" HTTP/1.1\r\nHost: x\r\n\r\n")
        assert _read(sock)[0] == 200
