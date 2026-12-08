"""Loader and route registration fixes of issue #115: reserved paths, runtime-only YAML errors, force edits."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from imnot.api.server import create_app
from imnot.engine import journal
from imnot.engine.router import _unregister_routes
from imnot.loader.yaml_loader import is_reserved_path, load_partners, parse_partner_yaml

_STATIC = """\
partner: {name}
datapoints:
  - name: ping
    pattern: static
    endpoints:
      - method: GET
        path: {path}
        response: {{status: 200, body: {{ok: true}}}}
"""


def _write(partners_dir: Path, name: str, text: str) -> None:
    (partners_dir / name).mkdir(parents=True, exist_ok=True)
    (partners_dir / name / "partner.yaml").write_text(text)


# ---------------------------------------------------------------------------
# #7 Reserved paths
# ---------------------------------------------------------------------------

_RESERVED = ["/healthz", "/healthz/", "/imnot", "/imnot/admin/partners", "/imnot/x", "/docs", "/docs/x", "/redoc"]


@pytest.mark.parametrize("path", [*_RESERVED, "/openapi.json", "/imnot/metrics"])
@pytest.mark.parametrize("strict", [False, True])
def test_a_partner_cannot_declare_one_of_imnots_own_paths(path, strict):
    with pytest.raises(ValueError, match="belongs to imnot itself"):
        parse_partner_yaml(_STATIC.format(name="p", path=path), strict=strict)


@pytest.mark.parametrize("path", ["/healthzcheck", "/docsign/v1", "/imnotes", "/v1/healthz", "/", "/{anything}"])
def test_paths_that_only_look_reserved_still_load(path):
    assert parse_partner_yaml(_STATIC.format(name="p", path=path), strict=True).datapoints[0].endpoints[0].path == path


def test_journal_and_loader_share_one_reserved_list():
    for path in ("/healthz", "/imnot/admin/requests", "/docs", "/redoc", "/openapi.json"):
        assert is_reserved_path(path) and not journal.is_mock_path(path)
    assert journal.is_mock_path("/healthzcheck") and not is_reserved_path("/healthzcheck")


def test_a_partner_with_a_reserved_path_is_skipped_and_healthz_survives_its_removal(tmp_path):
    partners_dir = tmp_path / "partners"
    _write(partners_dir, "good", _STATIC.format(name="good", path="/good/ping"))
    _write(partners_dir, "shadow", _STATIC.format(name="shadow", path="/healthz"))
    with TestClient(create_app(partners_dir=partners_dir, db_path=tmp_path / "t.db")) as c:
        assert [p["partner"] for p in c.get("/imnot/admin/partners").json()] == ["good"]
        assert c.get("/healthz").json()["status"] == "ok"
        assert c.post("/imnot/admin/partners", content=_STATIC.format(name="other", path="/healthz")).status_code == 422
        c.delete("/imnot/admin/partners/shadow")
        assert c.post("/imnot/admin/reload").status_code == 200
        assert c.get("/healthz").json()["status"] == "ok"
        assert c.get("/good/ping").json() == {"ok": True}


def test_unregister_never_removes_a_built_in_route(tmp_path):
    """Even if a built-in path got into the bookkeeping (an app built by hand), it stays."""
    with TestClient(create_app(partners_dir=None, db_path=tmp_path / "t.db")) as c:
        app: FastAPI = c.app
        app.state.registered_routes[("GET", "/healthz")] = "shadow/ping"
        app.state.registered_routes[("GET", "/openapi.json")] = "shadow/ping"
        _unregister_routes(app, {("GET", "/healthz"), ("GET", "/openapi.json")}, set())
        assert c.get("/healthz").status_code == 200
        assert c.get("/openapi.json").status_code == 200


# ---------------------------------------------------------------------------
# #8 YAML errors that used to pass the loader and fail at runtime
# ---------------------------------------------------------------------------

_FETCH = """\
partner: p
datapoints:
  - name: d
    pattern: fetch
    endpoints:
      - method: GET
        path: /p/d
{extra}
        response: {{status: 200}}
"""

_PAGINATED = """\
partner: p
datapoints:
  - name: d
    pattern: paginated
    pagination: {pagination}
    endpoints:
      - method: GET
        path: /p/d
"""

_CALLBACK = """\
partner: p
datapoints:
  - name: d
    pattern: callback
    endpoints:
      - method: POST
        path: /p/d
        response:
          callback_url_field: callbackUrl
          callback_delay_seconds: {delay}
"""

_POLLING = """\
partner: p
datapoints:
  - name: d
    pattern: polling
    endpoints:
      - {step1}
        method: POST
        path: /p/jobs
        response: {{generates_id: true, id_body_field: id}}
      - {step2}
        method: GET
        path: /p/jobs/{{id}}
        response: {{returns_payload: true}}
"""


@pytest.mark.parametrize(
    "text, message",
    [
        (_FETCH.format(extra="        validate: [a, b]"), "'validate' must be a mapping"),
        (_FETCH.format(extra="        validate: yes"), "'validate' must be a mapping"),
        (_FETCH.format(extra="        rate_limit: 60"), "'rate_limit' must be a mapping"),
        (_FETCH.format(extra="        rate_limit: [60]"), "'rate_limit' must be a mapping"),
        (_PAGINATED.format(pagination="offset_limit"), "'pagination' must be a mapping"),
        (_PAGINATED.format(pagination="[style, cursor]"), "'pagination' must be a mapping"),
        (
            _PAGINATED.format(
                pagination="{style: cursor, items_field: items, cursor_field: next, cursor_ttl_seconds: 1h}"
            ),
            "cursor_ttl_seconds",
        ),
        (
            _PAGINATED.format(
                pagination="{style: cursor, items_field: items, cursor_field: next, cursor_ttl_seconds: [1]}"
            ),
            "cursor_ttl_seconds",
        ),
        (_CALLBACK.format(delay='"5s"'), "callback_delay_seconds"),
        (_CALLBACK.format(delay=".inf"), "callback_delay_seconds"),
        (_CALLBACK.format(delay=".nan"), "callback_delay_seconds"),
        (_CALLBACK.format(delay="[1]"), "callback_delay_seconds"),
        (_POLLING.format(step1='step: "1"', step2='step: "1"'), "step number"),
        (_POLLING.format(step1="step: 1", step2="step: 1"), r"step number\(s\) \[1\]"),
        (_POLLING.format(step1="step: 1", step2="description: x"), "needs a 'step' number"),
    ],
)
def test_yaml_that_used_to_fail_at_runtime_is_rejected_by_the_loader(text, message):
    for strict in (False, True):
        with pytest.raises(ValueError, match=message):
            parse_partner_yaml(text, strict=strict)


def test_valid_values_of_the_new_checks_still_load():
    parse_partner_yaml(_CALLBACK.format(delay="0.5"), strict=True)
    parse_partner_yaml(_CALLBACK.format(delay="3"), strict=True)
    # Quoted numbers and other values the handlers always converted fine keep loading.
    parse_partner_yaml(_CALLBACK.format(delay='"5"'), strict=True)
    parse_partner_yaml(_POLLING.format(step1='step: "1"', step2='step: "2"'), strict=True)
    quoted = '{style: cursor, items_field: items, cursor_field: next, cursor_ttl_seconds: "3600"}'
    parse_partner_yaml(_PAGINATED.format(pagination=quoted), strict=True)
    parse_partner_yaml(_POLLING.format(step1="step: 1", step2="step: 2"), strict=True)
    for ttl in (0, 60):
        pagination = f"{{style: cursor, items_field: items, cursor_field: next, cursor_ttl_seconds: {ttl}}}"
        parse_partner_yaml(_PAGINATED.format(pagination=pagination), strict=True)


@pytest.mark.parametrize("text", ["partner: p\ndatapoints:\n  - name: [a]\n    pattern: {x: 1}\n    endpoints: [1]\n"])
def test_an_unexpected_shape_is_a_validation_error_not_a_crash(text):
    with pytest.raises(ValueError):
        parse_partner_yaml(text)


@pytest.mark.parametrize(
    "broken",
    [
        _FETCH.format(extra="        rate_limit: 60"),
        _PAGINATED.format(pagination="offset_limit"),
        _FETCH.format(extra="        validate: [a]"),
        "partner: p\ndatapoints:\n  - name: [a]\n    pattern: {x: 1}\n    endpoints: [1]\n",
        "\x00\x01 not yaml: [",
    ],
)
def test_one_broken_partner_does_not_stop_the_others(tmp_path, broken, caplog):
    partners_dir = tmp_path / "partners"
    _write(partners_dir, "a-broken", broken)
    _write(partners_dir, "good", _STATIC.format(name="good", path="/good/ping"))
    assert [p.partner for p in load_partners(partners_dir)] == ["good"]
    assert "Failed to load partner" in caplog.text
    with TestClient(create_app(partners_dir=partners_dir, db_path=tmp_path / "t.db")) as c:
        assert c.get("/good/ping").status_code == 200


def test_load_partners_survives_an_error_nobody_expected(tmp_path, monkeypatch):
    partners_dir = tmp_path / "partners"
    _write(partners_dir, "a-odd", _STATIC.format(name="odd", path="/odd"))
    _write(partners_dir, "good", _STATIC.format(name="good", path="/good/ping"))

    from imnot.loader import yaml_loader

    real = yaml_loader.load_payload_files

    def flaky(partner, payloads_dir):
        if partner.partner == "odd":
            raise RuntimeError("disk on fire")
        return real(partner, payloads_dir)

    monkeypatch.setattr(yaml_loader, "load_payload_files", flaky)
    assert [p.partner for p in load_partners(partners_dir)] == ["good"]


def test_post_partner_with_a_bad_shape_is_422_not_500(tmp_path):
    partners_dir = tmp_path / "partners"
    partners_dir.mkdir()
    with TestClient(create_app(partners_dir=partners_dir, db_path=tmp_path / "t.db")) as c:
        for text in (_FETCH.format(extra="        rate_limit: 60"), _PAGINATED.format(pagination="offset_limit")):
            r = c.post("/imnot/admin/partners", content=text)
            assert r.status_code == 422, r.text
        assert list(partners_dir.iterdir()) == []


# ---------------------------------------------------------------------------
# #9 POST /imnot/admin/partners?force=true applies the whole edit in classic mode
# ---------------------------------------------------------------------------

_BEFORE = """\
partner: shop
datapoints:
  - name: token
    pattern: oauth
    endpoints:
      - method: POST
        path: /shop/token
        response: {status: 200, expires_in: 60}
  - name: orders
    pattern: fetch
    endpoints:
      - method: GET
        path: /shop/orders
        response: {status: 200}
  - name: old
    pattern: static
    endpoints:
      - method: GET
        path: /shop/old
        response: {status: 200, body: {ok: true}}
  - name: job
    pattern: polling
    endpoints:
      - step: 1
        method: POST
        path: /shop/jobs
        response: {status: 202, generates_id: true, id_body_field: id}
      - step: 2
        method: GET
        path: /shop/jobs/{id}
        response: {status: 200, returns_payload: true}
"""

_AFTER = """\
partner: shop
datapoints:
  - name: token
    pattern: oauth
    endpoints:
      - method: POST
        path: /shop/token
        response: {status: 200, expires_in: 999}
  - name: orders
    pattern: fetch
    endpoints:
      - method: GET
        path: /shop/orders
        validate:
          query:
            shop: {required: true}
        fail: {status: 503, first_n: 1}
        response: {status: 201}
  - name: job
    pattern: polling
    endpoints:
      - step: 1
        method: POST
        path: /shop/jobs
        response: {status: 201, generates_id: true, id_body_field: job}
      - step: 2
        method: GET
        path: /shop/jobs/{id}
        response:
          status: 200
          returns_payload: true
          pending: {times: 1, status: 202}
"""


def test_classic_force_edit_applies_everything_without_a_restart(tmp_path):
    partners_dir = tmp_path / "partners"
    _write(partners_dir, "shop", _BEFORE)
    _write(partners_dir, "other", _STATIC.format(name="other", path="/other/ping"))
    with TestClient(create_app(partners_dir=partners_dir, db_path=tmp_path / "t.db")) as c:
        c.post("/imnot/admin/shop/orders/payload", json={"n": 1})
        c.post("/imnot/admin/shop/job/payload", json={"done": True})
        assert c.get("/shop/orders").status_code == 200
        assert c.post("/shop/token").json()["expires_in"] == 60

        r = c.post("/imnot/admin/partners?force=true", content=_AFTER)
        assert r.status_code == 200, r.text
        assert r.json()["routes_conflicts"] == []
        assert (partners_dir / "shop" / "partner.yaml").read_text() == _AFTER

        assert c.post("/shop/token").json()["expires_in"] == 999  # oauth
        assert c.get("/shop/orders?shop=1").status_code == 503  # fail: first_n
        assert c.get("/shop/orders").status_code == 422  # validate:
        ok = c.get("/shop/orders?shop=1")
        assert ok.status_code == 201 and ok.json() == {"n": 1}  # new status, payload kept
        assert c.get("/shop/old").status_code == 404  # datapoint removed by the edit
        submit = c.post("/shop/jobs")  # polling: new status, id field and pending
        assert submit.status_code == 201
        job = submit.json()["job"]
        assert [c.get(f"/shop/jobs/{job}").status_code for _ in range(2)] == [202, 200]

        # Nothing else moved: the other partner, the built-ins, no duplicate routes.
        assert c.get("/other/ping").json() == {"ok": True}
        assert c.get("/healthz").status_code == 200
        paths = [(tuple(r.methods), r.path) for r in c.app.router.routes if getattr(r, "path", "").startswith("/shop")]
        assert len(paths) == len(set(paths))
        assert c.post("/imnot/admin/reload").json()["status"] == "ok"
        assert c.get("/shop/orders").status_code == 422
