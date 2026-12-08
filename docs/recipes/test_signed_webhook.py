"""Recipe: a payment provider confirms a charge with a signed webhook, and retries it.

Mock: partners/bookingco/partner.yaml. The receiver below stands in for your service's webhook
endpoint: it fails the first delivery, so the test sees the retry.
"""

import hashlib
import hmac
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx
import pytest

SECRET = b"whsec_recipe_secret"  # callback_signature.secret in the YAML


@pytest.fixture
def webhook():
    """A local webhook endpoint that answers 500 to the first delivery and 200 afterwards."""
    deliveries = []

    class Receiver(BaseHTTPRequestHandler):
        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"]))
            deliveries.append({"body": body, "headers": dict(self.headers)})
            self.send_response(500 if len(deliveries) == 1 else 200)
            self.end_headers()

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Receiver)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    server.deliveries = deliveries
    server.url = f"http://127.0.0.1:{server.server_port}/webhooks/bookingco"
    yield server
    server.shutdown()
    server.server_close()


def wait_for(condition, seconds=5.0):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if condition():
            return
        time.sleep(0.05)
    raise AssertionError("timed out")


def test_payment_webhook_is_signed_and_retried(imnot_session, webhook):
    # What the provider will send to the webhook, for this test only
    event = {"type": "payment.succeeded", "payment_id": "{{request_id}}", "amount": 4200, "currency": "EUR"}
    imnot_session.set_payload("bookingco", "payment", event)

    # Your code creates the payment and says where to be called back
    response = httpx.post(
        f"{imnot_session.url}/bookingco/v1/payments",
        json={"amount": 4200, "currency": "EUR", "webhook_url": webhook.url},
        headers=imnot_session.headers,
    )
    assert response.status_code == 202
    payment_id = response.json()["request_id"]

    # The first delivery got a 500, so the provider tried again
    wait_for(lambda: len(webhook.deliveries) == 2)
    first, second = webhook.deliveries
    assert first["body"] == second["body"]

    # The signature is the HMAC of the exact bytes received: verify it like your service would
    expected = "sha256=" + hmac.new(SECRET, second["body"], hashlib.sha256).hexdigest()
    assert hmac.compare_digest(second["headers"]["X-BookingCo-Signature"], expected)
    assert second["headers"]["X-BookingCo-Event"] == "payment.succeeded"

    # And the event is the one uploaded, tied to this payment
    assert json.loads(second["body"]) == {**event, "payment_id": payment_id}
