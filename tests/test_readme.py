"""The examples of the README, and the long one of docs/pytest.md, run as written."""

import json
import re
import shlex
from pathlib import Path

from fastapi.testclient import TestClient

from imnot.api.server import create_app

ROOT = Path(__file__).parent.parent
README = (ROOT / "README.md").read_text(encoding="utf-8")
PYTEST_DOC = (ROOT / "docs" / "pytest.md").read_text(encoding="utf-8")

# What docs/pytest.md leaves to the reader: a service that hears the webhook and fetches the reservation
_SERVICE = """
import json, threading, httpx, pytest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

@pytest.fixture
def my_service(imnot_session):
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            event = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            url = f"{imnot_session.base_url}/harbourpms/v1/reservations/{event['reservationId']}"
            server.reservations[event["reservationId"]] = httpx.get(url).raise_for_status().json()
            self.send_response(200)
            self.end_headers()

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.reservations = {}
    server.webhook_url = f"http://127.0.0.1:{server.server_port}/webhooks"
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server
    server.shutdown()
    server.server_close()
"""


def _block(text, language, containing):
    return next(b for b in re.findall(rf"```{language}\n(.*?)```", text, re.S) if containing in b)


def _write_partner(root, name, text):
    folder = root / "partners" / name
    folder.mkdir(parents=True)
    (folder / "partner.yaml").write_text(text, encoding="utf-8")


def test_the_readme_test_runs(pytester):
    pytester.makeini("[pytest]\n")
    pytester.makepyfile(test_readme_example=_block(README, "python", "imnot_session"))
    _write_partner(pytester.path, "reportco", _block(README, "yaml", "partner: reportco"))
    pytester.runpytest_subprocess("-q").assert_outcomes(passed=1)


def test_the_readme_curl_commands_answer_what_it_says(tmp_path):
    _write_partner(tmp_path, "reportco", _block(README, "yaml", "partner: reportco"))
    job_id, checked = "", 0
    with TestClient(create_app(partners_dir=tmp_path / "partners", db_path=tmp_path / "t.db")) as client:
        for line in _block(README, "bash", "reportco/reports").splitlines():
            if not line.startswith("curl"):
                continue
            command, _, expected = line.partition("  #")
            args = shlex.split(command.replace("<job_id>", job_id))
            data = args[args.index("-d") + 1] if "-d" in args else None
            path = next(a for a in args if a.startswith("localhost:8000")).removeprefix("localhost:8000")
            answer = client.request("POST" if data or "POST" in args else "GET", path, content=data)
            assert answer.is_success, line
            job_id = answer.json().get("job_id", job_id)
            if expected and "job_id" not in expected:
                assert answer.json() == json.loads(expected)
                checked += 1
    assert job_id and checked == 2


def test_the_webhook_example_of_the_pytest_page_runs(pytester):
    pytester.makeini("[pytest]\n")
    pytester.makeconftest(_SERVICE)
    pytester.makepyfile(test_doc_example=_block(PYTEST_DOC, "python", "my_service"))
    _write_partner(pytester.path, "harbourpms", _block(PYTEST_DOC, "yaml", "partner: harbourpms"))
    pytester.runpytest_subprocess("-q").assert_outcomes(passed=1)
