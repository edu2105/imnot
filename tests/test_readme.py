"""The README's main example runs as written."""

import re
from pathlib import Path

README = (Path(__file__).parent.parent / "README.md").read_text(encoding="utf-8")

# What the README leaves to the reader: a service that hears the webhook and fetches the reservation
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


def test_the_main_example_runs(pytester):
    partner_yaml = next(b for b in re.findall(r"```yaml\n(.*?)```", README, re.S) if "partner: harbourpms" in b)
    test_code = next(b for b in re.findall(r"```python\n(.*?)```", README, re.S) if "my_service" in b)
    pytester.makeini("[pytest]\n")
    pytester.makeconftest(_SERVICE)
    pytester.makepyfile(test_readme_example=test_code)
    folder = pytester.path / "partners" / "harbourpms"
    folder.mkdir(parents=True)
    (folder / "partner.yaml").write_text(partner_yaml, encoding="utf-8")
    pytester.runpytest_subprocess("-q").assert_outcomes(passed=1)
