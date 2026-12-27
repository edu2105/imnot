"""Sessions carried by the base URL or by a credential, for clients that cannot send X-Imnot-Session."""

import base64

import pytest
from fastapi.testclient import TestClient

from imnot.api.server import create_app

_YAML = """\
partner: acme
datapoints:
  - name: token
    pattern: oauth
    endpoints:
      - {method: POST, path: /acme/token, response: {status: 200}}
  - name: rate
    pattern: fetch
    endpoints:
      - method: GET
        path: /acme/rate
        response: {status: 200}
        fail: {status: 503, first_n: 1}
  - name: rooms
    pattern: paginated
    pagination: {style: page_number_url, items_field: items, next_url_field: next, previous_url_field: prev}
    endpoints:
      - {method: GET, path: /acme/rooms, response: {status: 200}}
  - name: export
    pattern: polling
    endpoints:
      - step: 1
        method: POST
        path: /acme/exports
        response: {status: 202, generates_id: true, id_header: Location, id_header_value: "/acme/exports/{id}"}
      - step: 2
        method: GET
        path: /acme/exports/{id}
        response: {status: 200, returns_payload: true}
"""


def _client(tmp_path, **kwargs):
    (tmp_path / "partners" / "acme").mkdir(parents=True)
    (tmp_path / "partners" / "acme" / "partner.yaml").write_text(_YAML)
    app = create_app(
        partners_dir=tmp_path / "partners", db_path=tmp_path / "t.db", base_url="http://testserver", **kwargs
    )
    return TestClient(app)


@pytest.fixture
def client(tmp_path):
    with _client(tmp_path) as c:
        yield c


def _upload(client, datapoint, session, data):
    r = client.post(f"/imnot/admin/acme/{datapoint}/payload/session", json=data, headers={"X-Imnot-Session": session})
    assert r.status_code == 200, r.text


def _basic(user, password=""):
    return "Basic " + base64.b64encode(f"{user}:{password}".encode()).decode()


def test_url_prefix_selects_the_session_and_the_journal_records_the_partner_path(client):
    for sid in ("t1", "t2"):
        _upload(client, "rate", sid, {"session": sid})
        assert client.get(f"/imnot/s/{sid}/acme/rate").status_code == 503  # fail counters are per session too
        assert client.get(f"/imnot/s/{sid}/acme/rate").json() == {"session": sid}
    entries = client.get("/imnot/admin/requests?session=t2").json()
    assert [(e["path"], e["partner"]) for e in entries] == [("/acme/rate", "acme")] * 2


@pytest.mark.parametrize(
    "headers",
    [
        {"Authorization": "Bearer imnot_t1"},
        {"authorization": "Token imnot_t1"},
        {"Authorization": "imnot_t1"},
        {"X-App-Key": "imnot_t1"},
        {"Authorization": _basic("imnot_t1")},
        {"Authorization": _basic("client", "imnot_t1")},
        {"Authorization": "Bearer imnot_t1", "X-Imnot-Session": ""},
        {"Authorization": "Bearer imnot_other", "X-Imnot-Session": "t1"},  # the explicit header wins
    ],
)
def test_credential_selects_the_session(client, headers):
    _upload(client, "rate", "t1", {"ok": True})
    client.get("/acme/rate", headers=headers)
    assert client.get("/acme/rate", headers=headers).json() == {"ok": True}


@pytest.mark.parametrize(
    "headers",
    [
        {"Authorization": "Bearer sk_live_1"},
        {"Authorization": "Bearer imnot_"},
        {"Authorization": "Bearer imnot_a b"},
        {"Authorization": "Basic %%%"},
        {"Authorization": "Basic " + base64.b64encode(b"\xff\xfe").decode()},
        {"X-Note": "about imnot_t1"[6:] + " x"},
    ],
)
def test_other_credentials_are_not_a_session(client, headers):
    client.post("/imnot/admin/acme/rate/payload", json={"global": True})
    client.get("/acme/rate", headers=headers)
    assert client.get("/acme/rate", headers=headers).json() == {"global": True}


def test_prefix_wins_over_credential(client):
    _upload(client, "rate", "t1", {"s": 1})
    headers = {"Authorization": "Bearer imnot_t2"}
    client.get("/imnot/s/t1/acme/rate", headers=headers)
    assert client.get("/imnot/s/t1/acme/rate", headers=headers).json() == {"s": 1}


@pytest.mark.parametrize(
    "path", ["/imnot/s/t1/imnot/admin/partners", "/imnot/s/t1/healthz", "/imnot/s/t1", "/imnot/s/a b/x"]
)
def test_prefix_does_not_reach_imnots_own_routes(tmp_path, path):
    with _client(tmp_path, admin_key="secret") as client:
        assert client.get(path).status_code == 404
        assert client.get(path, headers={"Authorization": "Bearer secret"}).status_code == 404


def test_admin_key_that_looks_like_a_session_is_not_one(tmp_path):
    with _client(tmp_path, admin_key="imnot_key") as client:
        auth = {"Authorization": "Bearer imnot_key"}
        # With a session header this endpoint answers 400
        assert client.post("/imnot/admin/acme/rate/payload", json={"a": 1}, headers=auth).status_code == 200


def test_absolute_links_and_location_keep_the_prefix(client):
    _upload(client, "rooms", "t1", [1, 2, 3])
    page = client.get("/imnot/s/t1/acme/rooms?size=2").json()
    assert page["next"].startswith("http://testserver/imnot/s/t1/acme/rooms?")
    assert client.get(page["next"]).json()["items"] == [3]

    _upload(client, "export", "t1", {"rows": 2})
    location = client.post("/imnot/s/t1/acme/exports").headers["Location"]
    assert location.startswith("/imnot/s/t1/acme/exports/")
    assert client.get(location).json() == {"rows": 2}
    assert client.post("/acme/exports").headers["Location"].startswith("/acme/exports/")


@pytest.mark.parametrize(
    "request_kwargs",
    [
        {"data": {"grant_type": "client_credentials", "client_id": "app", "client_secret": "imnot_t1"}},
        {"json": {"clientId": "app", "clientSecret": "imnot_t1"}},
        {"headers": {"Authorization": _basic("app", "imnot_t1")}, "data": {"grant_type": "client_credentials"}},
        {"headers": {"X-Imnot-Session": "t1"}},
    ],
)
def test_oauth_token_carries_the_session_on(client, request_kwargs):
    _upload(client, "rooms", "t1", ["mine"])
    token = client.post("/acme/token", **request_kwargs).json()["access_token"]
    assert client.get("/acme/rooms", headers={"Authorization": f"Bearer {token}"}).json()["items"] == ["mine"]
    paths = [e["path"] for e in client.get("/imnot/admin/requests?session=t1").json()]
    assert paths == ["/acme/rooms", "/acme/token"]


@pytest.mark.parametrize("body", [b"", b"{bad", b'{"a": [1]}', b"\xff", b"client_secret=real"])
def test_oauth_token_without_a_session_is_the_usual_one(client, body):
    assert client.post("/acme/token", content=body).json()["access_token"].startswith("eyJ")
