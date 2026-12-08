"""Handler and egress fixes of issue #115: polling ids, the session header trap, callback bodies, Load Test."""

from __future__ import annotations

import asyncio
import gc
from pathlib import Path

import pytest
from click.testing import CliRunner
from fastapi.testclient import TestClient

from imnot import cli
from imnot.api.server import create_app
from imnot.engine import stress_router
from imnot.engine.egress import CallbackPolicy
from imnot.engine.patterns import push

_YAML = """\
partner: shop
datapoints:
  - name: report
    pattern: polling
    endpoints:
      - step: 1
        method: POST
        path: /shop/reports
        response: {status: 202, generates_id: true, id_body_field: id}
      - step: 2
        method: GET
        path: /shop/reports/{id}/status
        response: {status: 200, body: {state: done}}
      - step: 3
        method: GET
        path: /shop/reports/{id}
        response: {status: 200, returns_payload: true}
  - name: export
    pattern: polling
    endpoints:
      - step: 1
        method: POST
        path: /shop/exports
        response: {status: 202, generates_id: true, id_body_field: id}
      - step: 2
        method: GET
        path: /shop/exports/{id}/status
        response: {status: 200, body: {state: done}}
      - step: 3
        method: GET
        path: /shop/exports/{id}
        response: {status: 200, returns_payload: true}
  - name: notify
    pattern: callback
    endpoints:
      - method: POST
        path: /shop/notify
        response: {status: 202, callback_url_field: callbackUrl, callback_delay_seconds: "0.5"}
  - name: alert
    pattern: callback
    endpoints:
      - method: POST
        path: /shop/alert
        response: {status: 202, callback_url_field: callbackUrl}
"""


@pytest.fixture
def client(tmp_path, monkeypatch):
    d = tmp_path / "partners" / "shop"
    d.mkdir(parents=True)
    (d / "partner.yaml").write_text(_YAML)
    fired: list[dict] = []

    async def fake_fire_callback(**kwargs):
        fired.append(kwargs)

    monkeypatch.setattr(push, "fire_callback", fake_fire_callback)
    monkeypatch.setattr("imnot.engine.router.fire_callback", fake_fire_callback)
    app = create_app(partners_dir=tmp_path / "partners", db_path=tmp_path / "t.db")
    with TestClient(app) as c:
        c.fired = fired
        yield c


# ---------------------------------------------------------------------------
# #3 A polling id remembers its session and its datapoint
# ---------------------------------------------------------------------------


def test_fetch_without_the_header_never_falls_back_to_the_global_payload(client):
    client.post("/imnot/admin/shop/report/payload", json={"who": "global"})
    sid = client.post("/imnot/admin/shop/report/payload/session", json={"who": "t1"}).json()["session_id"]
    job = client.post("/shop/reports", headers={"X-Imnot-Session": sid}).json()["id"]

    assert client.get(f"/shop/reports/{job}").json() == {"who": "t1"}  # used to be the global payload
    assert client.get(f"/shop/reports/{job}", headers={"X-Imnot-Session": "other"}).json() == {"who": "t1"}

    # A session with no payload for this datapoint: 404, not the global payload.
    orphan = client.post("/shop/reports", headers={"X-Imnot-Session": "t2"}).json()["id"]
    r = client.get(f"/shop/reports/{orphan}")
    assert r.status_code == 404 and "t2" in r.json()["detail"]

    # Submitted without a session: global, whatever the fetch sends.
    plain = client.post("/shop/reports").json()["id"]
    assert client.get(f"/shop/reports/{plain}", headers={"X-Imnot-Session": sid}).json() == {"who": "global"}


def test_an_id_from_another_datapoint_is_unknown_on_fetch_and_status(client):
    client.post("/imnot/admin/shop/report/payload", json={"who": "report"})
    client.post("/imnot/admin/shop/export/payload", json={"who": "export"})
    report_id = client.post("/shop/reports").json()["id"]

    assert client.get(f"/shop/reports/{report_id}/status").status_code == 200
    assert client.get(f"/shop/reports/{report_id}").json() == {"who": "report"}
    for path in (f"/shop/exports/{report_id}", f"/shop/exports/{report_id}/status"):
        r = client.get(path)
        assert r.status_code == 404, path
        assert r.json() == {"detail": f"Unknown request ID: {report_id}"}


# ---------------------------------------------------------------------------
# #4 X-Imnot-Session on the global upload
# ---------------------------------------------------------------------------


def test_global_upload_with_the_session_header_is_refused_and_stores_nothing(client):
    client.post("/imnot/admin/shop/report/payload", json={"who": "everyone"})
    r = client.post("/imnot/admin/shop/report/payload", json={"who": "me"}, headers={"X-Imnot-Session": "s1"})
    assert r.status_code == 400
    assert "/imnot/admin/shop/report/payload/session" in r.json()["hint"]
    assert client.get("/imnot/admin/shop/report/payload").json()["payload"] == {"who": "everyone"}

    # The two right ways still work.
    assert client.post("/imnot/admin/shop/report/payload", json={"who": "all"}).status_code == 200
    empty = client.post("/imnot/admin/shop/report/payload", json={"who": "all"}, headers={"X-Imnot-Session": ""})
    assert empty.status_code == 200  # an empty header is no session, as on /payload/session
    s = client.post("/imnot/admin/shop/report/payload/session", json={"who": "me"}, headers={"X-Imnot-Session": "s1"})
    assert s.json() == {"session_id": "s1"}
    assert client.get("/imnot/admin/shop/report/payload", headers={"X-Imnot-Session": "s1"}).status_code == 200


# ---------------------------------------------------------------------------
# #10b Callback submit with a body it cannot use
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "body, detail",
    [
        ([1, 2], "must be a JSON object"),
        ("text", "must be a JSON object"),
        (7, "must be a JSON object"),
        ({"callbackUrl": 5}, "must be a string"),
        ({"callbackUrl": ["http://x"]}, "must be a string"),
        ({"callbackUrl": {"href": "http://x"}}, "must be a string"),
        ({"callbackUrl": ""}, "Missing required field"),
        ({}, "Missing required field"),
    ],
)
def test_callback_submit_with_an_unusable_body_is_a_400(client, body, detail):
    r = client.post("/shop/notify", json=body)
    assert r.status_code == 400, r.text
    assert detail in r.json()["detail"]
    assert client.fired == []


@pytest.mark.asyncio
async def test_policy_answers_for_a_url_that_is_not_a_string():
    assert await CallbackPolicy().problem(5) == "is not a valid URL"  # type: ignore[arg-type]
    assert await CallbackPolicy().problem(None) == "is not a valid URL"  # type: ignore[arg-type]


def test_list_partners_with_a_quoted_fractional_callback_delay(client):
    shop = client.get("/imnot/admin/partners").json()[0]
    assert shop["partner"] == "shop"  # int("0.5") used to make this a 500


# ---------------------------------------------------------------------------
# #10d Retrigger checks the owner of the request
# ---------------------------------------------------------------------------


def test_retrigger_only_through_the_datapoint_that_took_the_submit(client):
    request_id = client.post("/shop/notify", json={"callbackUrl": "http://127.0.0.1:9/hook"}).json()["request_id"]
    assert len(client.fired) == 1

    wrong = client.post(f"/imnot/admin/shop/alert/callback/{request_id}/retrigger")
    assert wrong.status_code == 404
    assert len(client.fired) == 1  # nothing fired with alert's payload and delivery settings

    right = client.post(f"/imnot/admin/shop/notify/callback/{request_id}/retrigger")
    assert right.status_code == 200
    assert len(client.fired) == 2 and client.fired[1]["datapoint"] == "notify"


# ---------------------------------------------------------------------------
# #6 and #10e Load Test
# ---------------------------------------------------------------------------


def _run(url: str) -> dict:
    return {"mode": "standalone", "target_url": url, "rate_per_second": 1, "total_count": 1}


@pytest.fixture
def no_stress_run(monkeypatch):
    started: list[str] = []

    async def fake_run_stress(run_id, config, store, stress_store):
        started.append(config["target_url"])
        await asyncio.sleep(0)

    monkeypatch.setattr(stress_router, "run_stress", fake_run_stress)
    return started


@pytest.mark.parametrize("url", ["http://169.254.169.254/latest/meta-data", "http://[fe80::1]/x"])
def test_load_test_never_targets_link_local_or_metadata(tmp_path, no_stress_run, url):
    with TestClient(create_app(partners_dir=None, db_path=tmp_path / "t.db")) as c:
        r = c.post("/imnot/admin/stress/run", json=_run(url))
        assert r.status_code == 422
        assert "link-local or cloud metadata" in r.json()["detail"]
        assert c.get("/imnot/admin/stress/runs").json() == []
    assert no_stress_run == []


def test_load_test_follows_the_callback_allowed_hosts(tmp_path, no_stress_run):
    app = create_app(partners_dir=None, db_path=tmp_path / "t.db", callback_allowed_hosts="10.20.0.0/16")
    with TestClient(app) as c:
        refused = c.post("/imnot/admin/stress/run", json=_run("http://127.0.0.1:15000/quitquitquit"))
        assert refused.status_code == 422
        assert "IMNOT_CALLBACK_ALLOWED_HOSTS" in refused.json()["detail"]
        assert c.post("/imnot/admin/stress/run", json=_run("http://10.20.1.5/orders")).status_code == 201
    assert no_stress_run == ["http://10.20.1.5/orders"]


def test_load_test_to_loopback_still_works_without_an_allowlist(tmp_path, no_stress_run):
    with TestClient(create_app(partners_dir=None, db_path=tmp_path / "t.db")) as c:
        assert c.post("/imnot/admin/stress/run", json=_run("http://127.0.0.1:9/x")).status_code == 201


@pytest.mark.asyncio
async def test_load_test_task_is_referenced_while_it_runs(tmp_path, monkeypatch):
    import httpx

    release = asyncio.Event()
    finished: list[str] = []

    async def slow_run_stress(run_id, config, store, stress_store):
        await release.wait()
        finished.append(run_id)

    monkeypatch.setattr(stress_router, "run_stress", slow_run_stress)
    stress_router._run_tasks.clear()
    app = create_app(partners_dir=None, db_path=tmp_path / "t.db")
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c:
            run_id = (await c.post("/imnot/admin/stress/run", json=_run("http://127.0.0.1:9/x"))).json()["run_id"]
            await asyncio.sleep(0)
            gc.collect()
            assert len(stress_router._run_tasks) == 1  # held until it ends
            release.set()
            await asyncio.gather(*stress_router._run_tasks)
            await asyncio.sleep(0)
    assert finished == [run_id]
    assert stress_router._run_tasks == set()  # and dropped afterwards


# ---------------------------------------------------------------------------
# #5 Start warning for any host that is not loopback
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "host, loopback",
    [
        ("127.0.0.1", True),
        ("127.0.0.2", True),
        ("::1", True),
        ("[::1]", True),
        ("localhost", True),
        ("LOCALHOST", True),
        ("0.0.0.0", False),
        ("::", False),
        ("192.168.1.20", False),
        ("10.0.0.5", False),
        ("imnot.internal", False),
    ],
)
def test_is_loopback_host(host, loopback):
    assert cli._is_loopback_host(host) is loopback


def _start(tmp_path: Path, monkeypatch, *args: str, env: dict | None = None):
    monkeypatch.setattr(cli.uvicorn, "run", lambda *a, **k: None)
    (tmp_path / "partners").mkdir(exist_ok=True)
    return CliRunner().invoke(
        cli.cli,
        ["start", "--partners-dir", str(tmp_path / "partners"), "--db", str(tmp_path / "i.db"), *args],
        env=env or {},
    )


@pytest.mark.parametrize("host", ["::", "192.168.1.20", "0.0.0.0", "imnot.internal"])
def test_start_warns_without_a_key_on_any_host_that_is_not_loopback(tmp_path, monkeypatch, host):
    result = _start(tmp_path, monkeypatch, "--host", host)
    assert result.exit_code == 0, result.output
    assert f"binding to {host} " in result.output and "IMNOT_ADMIN_KEY" in result.output


@pytest.mark.parametrize("host", ["127.0.0.1", "::1", "localhost"])
def test_start_does_not_warn_on_loopback(tmp_path, monkeypatch, host):
    result = _start(tmp_path, monkeypatch, "--host", host)
    assert result.exit_code == 0, result.output
    assert "no IMNOT_ADMIN_KEY" not in result.output


def test_start_does_not_warn_when_a_key_is_set(tmp_path, monkeypatch):
    result = _start(tmp_path, monkeypatch, "--host", "192.168.1.20", env={"IMNOT_ADMIN_KEY": "k" * 32})
    assert result.exit_code == 0, result.output
    assert "no IMNOT_ADMIN_KEY" not in result.output
