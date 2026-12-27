"""Signature schemes, the webhook: block and POST .../callback/fire."""

import base64
import hashlib
import hmac
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from fastapi.testclient import TestClient

from imnot.api.server import create_app
from imnot.engine.signing import SCHEMES, signature_headers
from imnot.loader.yaml_loader import parse_partner_yaml

BODY = b'{"a":"{id}"}'  # a body with braces must be signed as is
KEY64 = "whsec_" + base64.b64encode(b"key").decode()


def _hmac(key, message, algorithm=hashlib.sha256):
    return hmac.new(key, message, algorithm)


@pytest.mark.parametrize(
    "config, expected",
    [
        (
            {"scheme": "stripe", "secret": "whsec_k"},
            {"Stripe-Signature": "t=17,v1=" + _hmac(b"whsec_k", b"17." + BODY).hexdigest()},
        ),
        (
            {"scheme": "slack", "secret": "k"},
            {
                "X-Slack-Signature": "v0=" + _hmac(b"k", b"v0:17:" + BODY).hexdigest(),
                "X-Slack-Request-Timestamp": "17",
            },
        ),
        ({"scheme": "github", "secret": "k"}, {"X-Hub-Signature-256": "sha256=" + _hmac(b"k", BODY).hexdigest()}),
        (
            {"scheme": "shopify", "secret": "k"},
            {"X-Shopify-Hmac-Sha256": base64.b64encode(_hmac(b"k", BODY).digest()).decode()},
        ),
        (
            {"scheme": "standard-webhooks", "secret": KEY64},
            {
                "webhook-signature": "v1," + base64.b64encode(_hmac(b"key", b"ev.17." + BODY).digest()).decode(),
                "webhook-timestamp": "17",
                "webhook-id": "ev",
            },
        ),
        (
            {"scheme": "stripe", "secret": "k", "header": "X-Pms", "algorithm": "sha512"},
            {"X-Pms": "t=17,v1=" + _hmac(b"k", b"17." + BODY, hashlib.sha512).hexdigest()},
        ),
    ],
)
def test_signature_schemes(config, expected):
    assert signature_headers(config, BODY, "ev", 17) == expected


def _webhook_yaml(webhook, pattern="callback"):
    return (
        "partner: pms\ndatapoints:\n  - name: reservation\n"
        f"    pattern: {pattern}\n    webhook: {json.dumps(webhook)}\n"
    )


@pytest.mark.parametrize(
    "webhook, message",
    [
        ([], "'webhook' must be a mapping"),
        ({"uri": "x"}, "'webhook' must be a mapping"),
        ({"url": "ftp://x"}, "'webhook.url'"),
        ({"method": "SEND"}, "'webhook.method'"),
        ({"headers": []}, "'webhook.headers' must"),
        ({"retries": {"attempts": 0}}, "'webhook.retries.attempts'"),
        ({"signature": "k"}, "'webhook.signature' must be a mapping with keys"),
        ({"signature": {"secret": "k", "sheme": "stripe"}}, "'webhook.signature' must be a mapping with keys"),
        ({"signature": {"secret": "k", "scheme": "paypal"}}, "'webhook.signature.scheme' must be one of"),
        ({"signature": {"secret": "k", "scheme": ["stripe"]}}, "'webhook.signature.scheme' must be one of"),
        ({"signature": {"secret": "k", "header": 3}}, "'webhook.signature.header' must be a non-empty"),
        ({"signature": {"secret": "k", "encoding": "hex2"}}, "'webhook.signature.encoding'"),
        ({"signature": {"secret": "k", "signed": "{when}.{body}"}}, r"only knows \{body\}, \{id\}, \{timestamp\}"),
        ({"signature": {"secret": "k", "signed": "{id}"}}, r"must contain \{body\}"),
        ({"signature": {"secret": "k", "format": "v1="}}, r"must contain \{signature\}"),
        ({"signature": {"secret": "not base64!", "scheme": "standard-webhooks"}}, "must be base64"),
    ],
)
def test_bad_webhook_block_is_a_load_error(webhook, message):
    with pytest.raises(ValueError, match=message):
        parse_partner_yaml(_webhook_yaml(webhook))


def test_webhook_block_is_for_callback_and_every_scheme_loads():
    with pytest.raises(ValueError, match="only supported by the 'callback' pattern"):
        parse_partner_yaml(_webhook_yaml({}, pattern="fetch"))
    with pytest.raises(ValueError, match="needs a 'webhook:' block"):
        parse_partner_yaml("partner: p\ndatapoints: [{name: a, pattern: callback}]")
    for scheme in SCHEMES:
        parse_partner_yaml(_webhook_yaml({"signature": {"scheme": scheme, "secret": KEY64}}), strict=True)


@pytest.fixture
def receiver():
    """A webhook endpoint that answers the queued statuses, then 200."""
    received, statuses = [], []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"]))
            received.append({"json": json.loads(body), "body": body, "headers": dict(self.headers)})
            self.send_response(statuses.pop(0) if statuses else 200)
            self.end_headers()

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    server.received, server.statuses = received, statuses
    server.url = f"http://127.0.0.1:{server.server_port}/hook"
    yield server
    server.shutdown()
    server.server_close()


_PMS = """\
partner: pms
datapoints:
  - name: reservation
    pattern: callback
    webhook:
      headers: {X-Event-Id: "{{request_id}}"}
      signature: {scheme: standard-webhooks, secret: "%s"}
      retries: {attempts: 2, backoff_seconds: 0}
  - name: rates
    pattern: callback
    endpoints:
      - method: POST
        path: /pms/rates
        response: {status: 202, callback_url_field: url, callback_headers: {X-From: endpoint}}
"""
FIRE = "/imnot/admin/pms/reservation/callback/fire"


@pytest.fixture
def client(tmp_path):
    (tmp_path / "partners" / "pms").mkdir(parents=True)
    (tmp_path / "partners" / "pms" / "partner.yaml").write_text(_PMS % KEY64)
    with TestClient(create_app(partners_dir=tmp_path / "partners", db_path=tmp_path / "t.db")) as c:
        c.yaml = tmp_path / "partners" / "pms" / "partner.yaml"
        yield c


def test_fire_retries_and_reports_what_the_receiver_answered(client, receiver):
    client.post("/imnot/admin/pms/reservation/payload", json={"id": "{{request_id}}"})
    receiver.statuses[:] = [500]
    result = client.post(FIRE, json={"url": receiver.url}).json()
    assert result["status"] == "delivered" and result["attempts"] == [{"status": 500}, {"status": 200}]
    first, second = receiver.received
    assert first["json"] == {"id": result["request_id"]} and first["body"] == second["body"]
    assert first["headers"]["webhook-id"] == second["headers"]["webhook-id"] == result["request_id"]
    assert first["headers"]["X-Event-Id"] == result["request_id"]

    receiver.statuses[:] = [500, 500]
    assert client.post(FIRE, json={"url": receiver.url}).json()["status"] == "failed"


def test_the_same_event_can_be_delivered_twice(client, receiver):
    body = {"url": receiver.url, "payload": {"n": 1}, "request_id": "evt-1"}
    client.post(FIRE, json=body)
    client.post(FIRE, json=body)
    assert [r["headers"]["webhook-id"] for r in receiver.received] == ["evt-1", "evt-1"]
    assert receiver.received[0]["json"] == {"n": 1}


def test_fire_uses_the_session_payload(client, receiver):
    headers = {"X-Imnot-Session": "s1"}
    client.post("/imnot/admin/pms/reservation/payload/session", json={"s": 1}, headers=headers)
    assert client.post(FIRE, json={"url": receiver.url}, headers=headers).json()["status"] == "delivered"
    assert receiver.received[0]["json"] == {"s": 1}
    assert client.post(FIRE, json={"url": receiver.url}).status_code == 404  # nothing global


def test_fire_works_for_a_callback_with_a_submit(client, receiver):
    url = "/imnot/admin/pms/rates/callback/fire"
    assert client.post(url, json={"url": receiver.url, "payload": {}}).json()["status"] == "delivered"
    assert receiver.received[0]["headers"]["X-From"] == "endpoint"


def test_unreachable_receiver_is_a_result(client):
    result = client.post(FIRE, json={"url": "http://127.0.0.1:1/x", "payload": {}}).json()
    assert result["status"] == "failed" and "ConnectError" in result["attempts"][0]["error"]


@pytest.mark.parametrize(
    "content, status, message",
    [
        (b"{bad", 400, "Invalid JSON"),
        (b"[]", 400, "must be a JSON object"),
        (b'{"uri": "x"}', 400, "must be a JSON object"),
        (b"", 400, "Say where to send it"),
        (b'{"url": 3}', 400, "Say where to send it"),
        (b'{"url": "http://x", "request_id": "a\\nb"}', 400, "'request_id'"),
        (b'{"url": "http://169.254.169.254/x", "payload": {}}', 422, "link-local"),
    ],
)
def test_bad_fire_requests(client, content, status, message):
    r = client.post(FIRE, content=content)
    assert r.status_code == status and message in r.json()["detail"]


def test_reload_applies_webhook_edits_and_removal(client, receiver):
    client.yaml.write_text(f"{_webhook_yaml({'url': receiver.url, 'headers': {'X-New': '1'}})}")
    assert client.post("/imnot/admin/reload").status_code == 200
    assert client.post(FIRE, json={"payload": {"a": 1}}).json()["status"] == "delivered"
    assert receiver.received[0]["headers"]["X-New"] == "1"
    assert "webhook-id" not in receiver.received[0]["headers"]

    client.delete("/imnot/admin/partners/pms")
    assert client.post(FIRE, json={"payload": {}}).status_code == 404


def test_a_reload_with_a_broken_yaml_keeps_the_webhook_working(client, receiver):
    client.yaml.write_text("partner: [")
    assert client.post("/imnot/admin/reload").json()["status"] == "partial"
    assert client.post(FIRE, json={"url": receiver.url, "payload": {"id": 1}}).json()["status"] == "delivered"


def test_webhook_only_datapoint_is_listed_and_in_postman(client):
    dps = client.get("/imnot/admin/partners").json()[0]["datapoints"]
    assert dps[0]["endpoints"] == []
    assert "/callback/fire" in client.get("/imnot/admin/postman").text


def test_python_client_fires_in_its_session(client, receiver):
    from imnot.client import ImnotClient

    imnot = ImnotClient("http://testserver")
    imnot._http = client
    session = imnot.session("s9")
    session.set_payload("pms", "reservation", {"s": 9})
    assert session.fire_webhook("pms", "reservation", receiver.url)["status"] == "delivered"
    assert receiver.received[0]["json"] == {"s": 9}
    assert session.base_url == "http://testserver/imnot/s/s9" and session.api_key == "imnot_s9"


def test_builder_save_keeps_the_webhook_block():
    from imnot.partners import merge_unmanaged_fields

    merged = merge_unmanaged_fields(
        _webhook_yaml({"url": "http://x"}), "partner: pms\ndatapoints: [{name: reservation, pattern: callback}]"
    )
    assert parse_partner_yaml(merged).datapoints[0].webhook == {"url": "http://x"}
