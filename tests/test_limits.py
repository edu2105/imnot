"""Bounded state (issue #115): request size cap, journal body reading, counters, row caps, auth bytes."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from imnot.api.server import create_app
from imnot.config import ConfigError, load_config
from imnot.engine import journal, limits, session_store
from imnot.engine.journal import JournalMiddleware
from imnot.engine.patterns import push
from imnot.engine.session_store import SessionStore

PARTNERS_DIR = Path(__file__).parent.parent / "partners"

_YAML = """\
partner: flaky
datapoints:
  - name: charges
    pattern: fetch
    endpoints:
      - method: GET
        path: /flaky/charges
        fail: {status: 503, first_n: 1}
        response:
          status: 200
  - name: notify
    pattern: callback
    endpoints:
      - method: POST
        path: /flaky/notify
        response:
          status: 202
          callback_url_field: callbackUrl
  - name: report
    pattern: polling
    endpoints:
      - step: 1
        method: POST
        path: /flaky/reports
        response: {status: 202, generates_id: true, id_body_field: id}
      - step: 2
        method: GET
        path: /flaky/reports/{id}
        response:
          status: 200
          returns_payload: true
          pending: {times: 1, status: 202}
"""


def _client(tmp_path, **kwargs) -> TestClient:
    d = tmp_path / "partners" / "flaky"
    d.mkdir(parents=True)
    (d / "partner.yaml").write_text(_YAML)
    return TestClient(create_app(partners_dir=tmp_path / "partners", db_path=tmp_path / "l.db", **kwargs))


def _chunks(total: int, size: int = 1024):
    for _ in range(total // size):
        yield b"x" * size


# ---------------------------------------------------------------------------
# Request size cap (413)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("path", ["/flaky/notify", "/nobody/here", "/imnot/admin/flaky/charges/payload"])
def test_declared_body_over_the_limit_gets_413(tmp_path, path):
    with _client(tmp_path, max_request_bytes=1000) as c:
        r = c.post(path, content=b"x" * 1001)
        assert r.status_code == 413
        assert r.json() == {"detail": "Request body too large: the limit is 1000 bytes"}
        assert c.post(path, content=b"x" * 1000).status_code != 413


def test_chunked_body_over_the_limit_gets_413_even_if_the_handler_swallows_the_error(tmp_path):
    with _client(tmp_path, max_request_bytes=4096) as c:
        # No Content-Length: counted while the handler reads. Both handlers catch Exception around
        # request.json() and would answer 400 "Invalid JSON body".
        assert c.post("/flaky/notify", content=_chunks(64 * 1024)).status_code == 413
        assert c.post("/imnot/admin/flaky/charges/payload", content=_chunks(64 * 1024)).status_code == 413
        assert c.get("/imnot/admin/flaky/charges/payload").status_code == 404  # nothing was stored
        (entry,) = c.get("/imnot/admin/requests").json()
        assert entry["path"] == "/flaky/notify" and entry["status"] == 413


def test_default_limit_lets_a_large_payload_through(tmp_path):
    with _client(tmp_path) as c:
        big = {"rows": ["x" * 1000] * 2000}  # ~2 MB
        assert c.post("/imnot/admin/flaky/charges/payload", json=big).status_code == 200


def test_max_request_bytes_setting(tmp_path):
    assert load_config(None, {}).limits.max_request_bytes == 16 * 1024 * 1024
    assert load_config(None, {"IMNOT_LIMITS_MAX_REQUEST_BYTES": "2048"}).limits.max_request_bytes == 2048
    toml = tmp_path / "imnot.toml"
    toml.write_text("[limits]\nmax_request_bytes = 4096\n")
    assert load_config(toml, {}).limits.max_request_bytes == 4096
    for bad in ("0", "-5"):
        with pytest.raises(ConfigError, match="max_request_bytes"):
            load_config(None, {"IMNOT_LIMITS_MAX_REQUEST_BYTES": bad})
    toml.write_text('[limits]\nmax_request_bytes = "big"\n')
    with pytest.raises(ConfigError, match="max_request_bytes"):
        load_config(toml, {})


# ---------------------------------------------------------------------------
# Journal: bounded body read, entry written before the response ends
# ---------------------------------------------------------------------------


class _FakeStore:
    _conn = object()

    def __init__(self) -> None:
        self.entries: list[dict] = []

    def log_request(self, entry: dict) -> None:
        self.entries.append(entry)


@pytest.mark.asyncio
async def test_journal_holds_only_the_start_of_a_large_body():
    chunk = 32 * 1024
    sent = [{"type": "http.request", "body": b"a" * chunk, "more_body": i < 9} for i in range(10)]
    pending = list(sent)
    pulled_before_app: list[int] = []
    seen_by_app: list[dict] = []

    async def receive():
        return pending.pop(0)

    async def app(scope, receive, send):
        pulled_before_app.append(len(sent) - len(pending))
        while True:
            message = await receive()
            seen_by_app.append(message)
            if not message.get("more_body"):
                break
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    store = _FakeStore()
    scope = {
        "type": "http",
        "method": "POST",
        "path": "/x",
        "query_string": b"",
        "headers": [],
        "app": SimpleNamespace(state=SimpleNamespace(store=store, registered_routes={})),
    }

    async def send(message):
        pass

    await JournalMiddleware(app)(scope, receive, send)

    # 64 KB limit, 32 KB chunks: three chunks are read ahead (the third proves there is more), not ten.
    assert pulled_before_app == [3]
    assert b"".join(m["body"] for m in seen_by_app) == b"a" * chunk * 10  # the app still gets every byte
    (entry,) = store.entries
    assert len(entry["body"]) == journal.MAX_BODY_BYTES and entry["body_truncated"] is True


def test_journal_entry_of_a_callback_submit_exists_before_the_callback_runs(tmp_path, monkeypatch):
    seen: list[list[dict]] = []

    async def fake_fire_callback(store, **kwargs):
        seen.append(store.list_requests())

    monkeypatch.setattr(push, "fire_callback", fake_fire_callback)
    with _client(tmp_path) as c:
        assert c.post("/flaky/notify", json={"callbackUrl": "http://127.0.0.1:9/hook"}).status_code == 202
    ((entry,),) = seen
    assert entry["path"] == "/flaky/notify" and entry["status"] == 202


def test_journal_still_records_a_handler_that_crashes(tmp_path, monkeypatch):
    def boom(*args, **kwargs):
        raise RuntimeError("boom")

    with _client(tmp_path) as c:
        monkeypatch.setattr(c.app.state.store, "resolve_payload", boom)
        c.get("/flaky/charges")  # first_n: 1 → 503
        with pytest.raises(RuntimeError):
            c.get("/flaky/charges")
        monkeypatch.undo()
        crashed, failed = c.get("/imnot/admin/requests").json()
    assert failed["status"] == 503 and crashed["status"] is None


# ---------------------------------------------------------------------------
# In-memory counters
# ---------------------------------------------------------------------------


def test_count_call_evicts_the_oldest_key(monkeypatch):
    monkeypatch.setattr(limits, "MAX_COUNTERS", 3)
    counters: dict[str, int] = {}
    assert [limits.count_call(counters, k) for k in ("a", "a", "b", "c")] == [0, 1, 0, 0]
    assert limits.count_call(counters, "d") == 0
    assert list(counters) == ["b", "c", "d"]
    assert limits.count_call(counters, "b") == 1  # a known key never evicts
    assert len(counters) == 3


def test_fault_counters_stay_bounded_for_any_number_of_sessions(tmp_path, monkeypatch):
    monkeypatch.setattr(limits, "MAX_COUNTERS", 5)
    with _client(tmp_path) as c:
        for i in range(20):
            assert c.get("/flaky/charges", headers={"X-Imnot-Session": f"s{i}"}).status_code == 503
        assert len(c.app.state.fault_counters) == 5


def test_pending_counters_stay_bounded(tmp_path, monkeypatch):
    monkeypatch.setattr(limits, "MAX_COUNTERS", 2)
    with _client(tmp_path) as c:
        c.post("/imnot/admin/flaky/report/payload", json={"ok": True})
        ids = [c.post("/flaky/reports").json()["id"] for _ in range(3)]
        for request_id in ids:
            assert c.get(f"/flaky/reports/{request_id}").status_code == 202
        # The newest two are remembered as done; the first was pushed out and is pending once more.
        assert [c.get(f"/flaky/reports/{i}").status_code for i in (ids[2], ids[1])] == [200, 200]
        assert c.get(f"/flaky/reports/{ids[0]}").status_code == 202


# ---------------------------------------------------------------------------
# Row caps
# ---------------------------------------------------------------------------


@pytest.fixture
def store(tmp_path):
    s = SessionStore(db_path=tmp_path / "rows.db")
    s.init()
    yield s
    s.close()


def _count(store: SessionStore, table: str) -> int:
    return store._conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


def test_async_and_push_requests_keep_the_newest_rows(store, monkeypatch):
    monkeypatch.setattr(session_store, "MAX_TRACKED_ROWS", 3)
    polls = [store.register_async_request("p", "d", None) for _ in range(5)]
    pushes = [store.store_push_request("p", "d", None, "http://x/h", "POST") for _ in range(5)]
    assert [store.get_async_request(i) is not None for i in polls] == [False, False, True, True, True]
    assert [store.get_push_request(i) is not None for i in pushes] == [False, False, True, True, True]
    assert _count(store, "async_requests") == 3 and _count(store, "push_requests") == 3


def test_cursors_without_ttl_are_capped(store, monkeypatch):
    monkeypatch.setattr(session_store, "MAX_TRACKED_ROWS", 3)
    cursors = [store.store_cursor("p", "d", None, offset=i, ttl_seconds=0) for i in range(5)]
    assert [store.resolve_cursor(c) for c in cursors] == [None, None, 2, 3, 4]
    assert _count(store, "paginated_cursors") == 3


def test_row_cap_still_holds_after_expired_cursors_were_deleted(store, monkeypatch):
    monkeypatch.setattr(session_store, "MAX_TRACKED_ROWS", 3)
    keep = store.store_cursor("p", "d", None, offset=0, ttl_seconds=0)
    for i in range(2):
        store.store_cursor("p", "d", None, offset=i, ttl_seconds=1)
    assert store.expire_cursors("9999") == 2  # the two newest rows go: the next rowid is reused
    newer = [store.store_cursor("p", "d", None, offset=10 + i, ttl_seconds=0) for i in range(3)]
    assert store.resolve_cursor(keep) is None
    assert [store.resolve_cursor(c) for c in newer] == [10, 11, 12]


def test_sessions_and_payloads_are_never_pruned(store, monkeypatch):
    monkeypatch.setattr(session_store, "MAX_TRACKED_ROWS", 2)
    sessions = [store.store_session_payload("p", "d", {"n": i}) for i in range(6)]
    for i in range(6):
        store.store_global_payload("p", f"d{i}", {"n": i})
        store.register_async_request("p", "d", sessions[0])
    assert [store.resolve_payload("p", "d", s) for s in sessions] == [{"n": i} for i in range(6)]
    assert _count(store, "global_payloads") == 6


def test_an_existing_database_over_the_cap_is_trimmed_on_the_next_insert(store, monkeypatch):
    old = [store.register_async_request("p", "d", None) for _ in range(6)]
    monkeypatch.setattr(session_store, "MAX_TRACKED_ROWS", 3)
    new = store.register_async_request("p", "d", None)
    assert _count(store, "async_requests") == 3
    assert store.get_async_request(old[3]) is None and store.get_async_request(old[4]) is not None
    assert store.get_async_request(new) is not None


# ---------------------------------------------------------------------------
# Admin key compared as bytes
# ---------------------------------------------------------------------------


def test_non_ascii_authorization_header_is_a_401_not_a_500(tmp_path):
    app = create_app(partners_dir=PARTNERS_DIR, db_path=tmp_path / "a.db", admin_key="a-long-enough-secret")
    with TestClient(app) as c:
        r = c.get("/imnot/admin/partners", headers={"Authorization": "Bearer clé".encode("utf-8")})
        assert r.status_code == 401
        assert c.get("/imnot/admin/partners", headers={"Authorization": b"Bearer \xff\xfe"}).status_code == 401


def test_admin_key_with_non_ascii_characters_still_works(tmp_path):
    key = "clé-secrète-123456"
    app = create_app(partners_dir=PARTNERS_DIR, db_path=tmp_path / "a.db", admin_key=key)
    with TestClient(app) as c:
        assert (
            c.get("/imnot/admin/partners", headers={"Authorization": f"Bearer {key}".encode("utf-8")}).status_code
            == 200
        )
        assert c.get("/imnot/admin/partners", headers={"Authorization": b"Bearer cl\xe9"}).status_code == 401
