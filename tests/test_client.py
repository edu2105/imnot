"""ImnotClient against a real server, started by the plugin's own `imnot` fixture (partners/ of this repo)."""

from __future__ import annotations

import httpx
import pytest

from imnot.client import ImnotClient, ImnotError

CHARGES = "/bookingco/v1/charges"


def test_health_reports_a_stateless_server_without_auth(imnot):
    health = imnot.health()
    assert health["status"] == "ok"
    assert health["stateless"] is True
    assert health["auth_required"] is False


def test_session_payload_is_served_only_with_the_session_headers(imnot, imnot_session):
    imnot_session.set_payload("bookingco", "charges", {"amount": 100})

    with_session = httpx.get(imnot_session.url + CHARGES, headers=imnot_session.headers)
    assert with_session.json() == {"amount": 100}
    other_session = httpx.get(imnot.url + CHARGES, headers=imnot.session().headers)
    assert other_session.status_code == 404


def test_one_session_covers_several_datapoints(imnot, imnot_session):
    imnot_session.set_payload("bookingco", "charges", {"amount": 1})
    imnot_session.set_payload("staylink", "report", {"hotel": "H1"})

    sessions = httpx.get(imnot.url + "/imnot/admin/sessions").json()
    mine = {(s["partner"], s["datapoint"]) for s in sessions if s["session_id"] == imnot_session.id}
    assert mine == {("bookingco", "charges"), ("staylink", "report")}


def test_session_requests_returns_only_its_own_entries_with_parsed_json(imnot, imnot_session):
    httpx.post(imnot.url + "/staylink/reports", json={"hotel": "H1"}, headers=imnot_session.headers)
    httpx.post(imnot.url + "/staylink/reports", json={"hotel": "OTHER"}, headers=imnot.session().headers)

    entries = imnot_session.requests()
    assert [e["json"] for e in entries] == [{"hotel": "H1"}]
    assert entries[0]["partner"] == "staylink"
    assert entries[0]["status"] == 202
    assert imnot_session.requests("bookingco") == []
    assert imnot_session.requests(method="GET") == []


def test_requests_json_is_none_for_an_empty_or_non_json_body(imnot, imnot_session):
    httpx.post(imnot.url + "/staylink/reports", content=b"<xml/>", headers=imnot_session.headers)
    httpx.get(imnot.url + CHARGES, headers=imnot_session.headers)

    assert [e["json"] for e in imnot_session.requests()] == [None, None]


def test_requests_is_newest_first_and_clear_requests_drops_one_session(imnot, imnot_session):
    for n in (1, 2):
        httpx.post(imnot.url + "/staylink/reports", json={"n": n}, headers=imnot_session.headers)

    assert [e["json"]["n"] for e in imnot.requests(session=imnot_session.id)] == [2, 1]
    assert len(imnot.requests(session=imnot_session.id, limit=1)) == 1
    assert imnot.clear_requests(session=imnot_session.id) == 2
    assert imnot_session.requests() == []


def test_global_payload_and_use_global(imnot, imnot_session):
    imnot.set_payload("bookingco", "charges", {"amount": 7})
    assert imnot.get_payload("bookingco", "charges") == {"amount": 7}
    assert httpx.get(imnot.url + CHARGES).json() == {"amount": 7}
    # With the session header there is no fallback to the global payload…
    assert httpx.get(imnot.url + CHARGES, headers=imnot_session.headers).status_code == 404
    # …until it is copied into the session.
    imnot_session.use_global("bookingco", "charges")
    assert httpx.get(imnot.url + CHARGES, headers=imnot_session.headers).json() == {"amount": 7}


def test_session_delete_drops_its_payloads_and_tolerates_an_empty_session(imnot):
    session = imnot.session("my-test.id:1")
    session.delete()  # nothing set yet: not an error
    session.set_payload("bookingco", "charges", {"amount": 1})
    session.delete()
    assert httpx.get(imnot.url + CHARGES, headers=session.headers).status_code == 404


def test_reset_faults_is_accepted(imnot):
    imnot.reset_faults()


def test_admin_error_carries_status_and_detail(imnot):
    with pytest.raises(ImnotError, match=r"returned 404"):
        imnot.set_payload("nope", "nothing", {})
    with pytest.raises(ImnotError, match=r"returned 400: Session id must be"):
        imnot.session("bad id!").set_payload("bookingco", "charges", {})


def test_unreachable_server_raises_imnot_error():
    with ImnotClient("http://127.0.0.1:9", timeout=0.5) as client:
        with pytest.raises(ImnotError, match="failed"):
            client.health()


def test_admin_key_is_sent_as_bearer_token():
    client = ImnotClient("http://127.0.0.1:9/", admin_key="k" * 20)
    assert client.url == "http://127.0.0.1:9"
    assert client._http.headers["Authorization"] == "Bearer " + "k" * 20
    client.close()
