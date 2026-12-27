"""Recipe: a hotel PMS announces a reservation with a webhook, and your service fetches the details.

Mock: partners/harbourpms/partner.yaml. ``ReservationSync`` stands in for your service. It owns its
HTTP client and knows nothing about imnot: the session travels in the credentials it already sends.
"""

import base64
import hashlib
import hmac
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx
import pytest

KEY = base64.b64decode("aGFyYm91ci1yZWNpcGUtc2VjcmV0")  # webhook.signature.secret in the YAML, after "whsec_"


class ReservationSync:
    """On each webhook: check the signature, skip repeated events, fetch the reservation, store it."""

    def __init__(self, base_url, client_id, client_secret):
        self.api = httpx.Client(base_url=base_url)
        self.credentials = {"client_id": client_id, "client_secret": client_secret}
        self.seen = set()
        self.saved = []

    def handle(self, headers, body):
        signed = f"{headers['webhook-id']}.{headers['webhook-timestamp']}.".encode() + body
        expected = "v1," + base64.b64encode(hmac.new(KEY, signed, hashlib.sha256).digest()).decode()
        if not hmac.compare_digest(headers["webhook-signature"], expected):
            return 401
        if headers["webhook-id"] in self.seen:
            return 200
        token = self.api.post(
            "/harbourpms/oauth/token", data={"grant_type": "client_credentials", **self.credentials}
        ).json()["access_token"]
        reservation = self.api.get(
            f"/harbourpms/v1/reservations/{json.loads(body)['reservationId']}",
            headers={"Authorization": f"Bearer {token}"},
        )
        reservation.raise_for_status()
        self.saved.append(reservation.json())
        self.seen.add(headers["webhook-id"])
        return 200


@pytest.fixture
def service(imnot_session):
    """Your service, listening for webhooks, with a client secret that carries this test's session."""
    sync = ReservationSync(imnot_session.url, client_id="my-app", client_secret=imnot_session.api_key)

    class Receiver(BaseHTTPRequestHandler):
        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"]))
            self.send_response(sync.handle(self.headers, body))
            self.end_headers()

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Receiver)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    sync.webhook_url = f"http://127.0.0.1:{server.server_port}/webhooks/harbourpms"
    yield sync
    server.shutdown()
    server.server_close()
    sync.api.close()


@pytest.mark.parametrize("nights", [1, 14])  # the same reservation id with other data: no clash between tests
def test_new_reservation_is_fetched_and_stored_once(imnot_session, service, nights):
    reservation = {"id": "R-100", "hotel": "LIS01", "nights": nights}
    imnot_session.set_payload("harbourpms", "reservation", {"R-100": reservation})
    imnot_session.set_payload("harbourpms", "reservation-created", {"reservationId": "R-100"})

    # The PMS announces it. fire_webhook returns once your endpoint has answered
    delivery = imnot_session.fire_webhook("harbourpms", "reservation-created", service.webhook_url)
    assert delivery["status"] == "delivered"
    assert service.saved == [reservation]

    # PMSs deliver "at least once": the same event again must not create a second reservation
    imnot_session.fire_webhook(
        "harbourpms", "reservation-created", service.webhook_url, request_id=delivery["request_id"]
    )
    assert service.saved == [reservation]

    # Everything the service asked the PMS for, though it never sent an imnot header
    assert [entry["path"] for entry in reversed(imnot_session.requests())] == [
        "/harbourpms/oauth/token",
        "/harbourpms/v1/reservations/R-100",
    ]


@pytest.mark.parametrize("variant", [None, "long_stay"])
def test_smoke_with_an_invented_reservation(imnot_session, service, variant):
    """No demo environment and no reservation that has to exist there: `entities:` in the YAML makes one up."""
    booking = imnot_session.create("harbourpms", "reservation", variant)

    imnot_session.fire_webhook("harbourpms", "reservation-created", service.webhook_url)
    assert service.saved[-1]["id"] == booking["id"]
    assert service.saved[-1]["checkOut"] == booking["check_out"]

    # The guest cancels: the same reservation, announced again
    booking.update("cancelled")
    imnot_session.fire_webhook("harbourpms", "reservation-created", service.webhook_url)
    assert (service.saved[-1]["id"], service.saved[-1]["status"]) == (booking["id"], "CANCELLED")
