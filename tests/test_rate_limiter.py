"""Rate limits: rules, algorithms, scopes, responses and the report."""

import asyncio
import base64
import logging
from email.utils import parsedate_to_datetime

import httpx
import pytest
from fastapi.testclient import TestClient

import imnot.engine.rate_limiter as rl
from imnot.api.server import create_app
from imnot.client import ImnotClient
from imnot.engine.rate_limiter import RateLimiter
from imnot.engine.rate_rules import ALGORITHMS, parse_duration, parse_rules
from imnot.loader.yaml_loader import parse_partner_yaml
from imnot.partners import merge_unmanaged_fields

T0 = 1_800_000_000.0  # a multiple of 60 and of 86400 / 4: starts a clock window


def _rule(**raw):
    return parse_rules({"per": "10s", **raw} if raw.get("algorithm") != "concurrency" else raw, "x", "GET /x")[0]


def _run(rule, times, cost=1, limiter=None):
    """Which of the requests at T0 + *times* are allowed."""
    limiter = limiter or RateLimiter()
    return [limiter.check("p", [(rule, (), cost)], T0 + t)[0] for t in times]


def _verdict(rule, times, cost=1):
    limiter = RateLimiter()
    for t in times:
        _, checks = limiter.check("p", [(rule, (), cost)], T0 + t)
    return checks[0].verdict


# ---------------------------------------------------------------------------
# Algorithms
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("algorithm", ["sliding_window", "sliding_counter", "fixed_window", "token_bucket"])
def test_limit_is_reached_and_retry_after_is_enough(algorithm):
    rule = _rule(algorithm=algorithm, limit=3)
    assert _run(rule, [0, 0, 0, 0]) == [True, True, True, False]
    retry = _verdict(rule, [0, 0, 0, 0]).retry_after
    assert 0 < retry <= 20
    assert _run(rule, [0, 0, 0, 0, retry + 0.001])[-1] is True
    assert _run(rule, [0, 0, 0, 0, retry - 0.01])[-1] is False


def test_only_a_fixed_window_lets_a_double_burst_through_at_the_boundary():
    times = [9.9] * 3 + [10.1] * 3
    assert _run(_rule(algorithm="fixed_window", limit=3), times) == [True] * 6
    for algorithm in ("sliding_window", "sliding_counter", "token_bucket"):
        assert _run(_rule(algorithm=algorithm, limit=3), times)[3:] == [False] * 3, algorithm


def test_fixed_window_from_the_first_request():
    rule = _rule(algorithm="fixed_window", limit=1, window="first_request")
    assert _run(rule, [7, 12, 16.9, 17]) == [True, False, False, True]


def test_daily_quota_restarts_at_midnight_utc():
    midnight = 86400 - T0 % 86400
    rule = _rule(algorithm="fixed_window", limit=1, per="1d")
    assert _run(rule, [0, midnight - 1, midnight]) == [True, False, True]


def test_token_bucket_burst_then_steady_rate():
    rule = _rule(algorithm="token_bucket", limit=10, burst=2)  # one token per second
    assert _run(rule, [0, 0, 0, 1, 1, 100, 100, 100]) == [True, True, False, True, False, True, True, False]


def test_requests_per_minute_is_a_token_bucket():
    rule = parse_rules({"requests_per_minute": 60}, "x", "GET /x")[0]
    assert (rule.algorithm, rule.limit, rule.per, rule.burst) == ("token_bucket", 60, 60, 60)
    assert rule.text == "60 requests per minute"


def test_leaky_bucket_queues_and_then_rejects():
    rule = _rule(algorithm="leaky_bucket", limit=10, burst=2)  # one per second, two may wait
    limiter = RateLimiter()
    results = [limiter.check("p", [(rule, (), 1)], T0) for _ in range(4)]
    assert [allowed for allowed, _ in results] == [True, True, True, False]
    assert [c[0].verdict.wait for _, c in results[:3]] == pytest.approx([0, 1, 2])
    assert results[3][1][0].verdict.retry_after == pytest.approx(1)
    assert limiter.check("p", [(rule, (), 1)], T0 + 1.001)[0] is True


def test_concurrency_frees_the_slot():
    rule = _rule(algorithm="concurrency", limit=1)
    limiter = RateLimiter()
    allowed, checks = limiter.check("p", [(rule, (), 1)], T0)
    assert allowed and limiter.check("p", [(rule, (), 1)], T0)[0] is False
    limiter.release(checks)
    assert limiter.check("p", [(rule, (), 1)], T0)[0] is True


def test_costs_add_up():
    assert _run(_rule(limit=10), [0, 0, 0], cost=4) == [True, True, False]
    for algorithm in ("sliding_window", "sliding_counter", "fixed_window", "token_bucket"):
        verdict = _verdict(_rule(algorithm=algorithm, limit=10), [0], cost=11)  # can never fit
        assert not verdict.allowed and verdict.retry_after > 0, algorithm


def test_rejected_requests_can_count_and_can_block():
    # Retrying every 4 s: normally one gets in when the first expires; if rejections count, never again
    assert _run(_rule(limit=1), [0, 4, 8, 12]) == [True, False, False, True]
    assert _run(_rule(limit=1, count_rejected=True), [0, 4, 8, 12, 16]) == [True, False, False, False, False]
    blocked = _rule(limit=1, block_for="1m")
    assert _run(blocked, [0, 1, 30, 60.9, 61.1]) == [True, False, False, False, True]
    assert _verdict(blocked, [0, 1]).retry_after == 60
    assert _verdict(blocked, [0, 1, 31]).retry_after == 30


def test_a_request_rejected_by_one_rule_does_not_use_up_the_others():
    second, day = _rule(name="s", limit=1, per="1s"), _rule(name="d", limit=2, per="1d")
    limiter = RateLimiter()
    results = [limiter.check("p", [(second, (), 1), (day, (), 1)], T0 + t)[0] for t in (0, 0.1, 0.2, 2, 4)]
    assert results == [True, False, False, True, False]


def test_state_is_bounded(monkeypatch):
    monkeypatch.setattr(rl, "MAX_COUNTERS", 3)
    monkeypatch.setattr(rl, "MAX_WINDOW_ENTRIES", 5)
    limiter, rule = RateLimiter(), _rule(limit=1000)
    for i in range(10):
        limiter.check("p", [(rule, (str(i),), 1)], T0)
    assert [key[-1] for key in limiter._entries] == [("7",), ("8",), ("9",)]
    for _ in range(10):
        limiter.check("p", [(rule, ("9",), 1)], T0)
    state = limiter._entries[("p", "GET /x", rule.name, None, ("9",))].state
    assert len(state.log) == state.total == 5


def test_rejection_is_logged(caplog):
    with caplog.at_level(logging.DEBUG, logger="imnot.http"):
        _run(_rule(limit=1, name="burst"), [0, 0])
    assert "'burst' exceeded" in caplog.text


# ---------------------------------------------------------------------------
# YAML
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "value, seconds",
    [(30, 30), ("500ms", 0.5), ("1.5s", 1.5), ("1m", 60), ("2h", 7200), ("1d", 86400)]
    + [(v, None) for v in (0, -1, True, None, "", "1 week", "m", [], float("inf"))],
)
def test_durations(value, seconds):
    assert parse_duration(value) == seconds


@pytest.mark.parametrize(
    "raw, message",
    [
        ({"limit": 1}, "'per' must be a duration"),
        ({"limit": 0, "per": 1}, "'limit' must be a positive integer"),
        ({"limit": 1, "per": 1, "algorithm": "gcra"}, "'algorithm' must be one of"),
        ({"limit": 1, "per": 1, "algorithm": ["x"]}, "'algorithm' must be one of"),
        ({"limit": 1, "per": 1, "algorithm": "concurrency"}, "'per' does not apply"),
        ({"limit": 1, "per": 1, "burst": 2}, "'burst' only applies"),
        ({"limit": 1, "per": 1, "burst": 0, "algorithm": "token_bucket"}, "'burst' must be"),
        ({"limit": 1, "per": "1m", "burst": 2, "algorithm": "leaky_bucket"}, "wait more than 60 seconds"),
        ({"limit": 1, "per": 1, "window": "clock"}, "only for fixed_window"),
        ({"limit": 1, "per": 1, "by": "user"}, "'by' takes"),
        ({"limit": 1, "per": 1, "unit": "bytes"}, "'unit'"),
        ({"limit": 1, "per": 1, "enforce": "no"}, "'enforce' must be true or false"),
        ({"limit": 1, "algorithm": "concurrency", "count_rejected": True}, "'count_rejected' does not apply"),
        ({"limit": 1, "per": 1, "block_for": "x"}, "'block_for'"),
        ({"limit": 1, "per": 1, "headers": "github"}, "'headers' must be one of"),
        ({"limit": 1, "per": 1, "retry_after": "ms"}, "'retry_after'"),
        ({"limit": 1, "per": 1, "name": "a b"}, "'name' must be"),
        ({"limit": 1, "per": 1, "only": "GET /x"}, "unknown key"),
        ({"limit": 1, "per": 1, "error": {"body": {}}}, "'error.status'"),
        ({"requests_per_minute": 1, "burst": 2}, "next to 'requests_per_minute'"),
        ([], "at least one rule"),
        ([1], "must be a mapping"),
        ([{"limit": 1, "per": 1}, {"limit": 1, "per": 1}], "more than one rule named"),
    ],
)
def test_bad_rules_are_load_errors(raw, message):
    endpoint = {"method": "GET", "path": "/x", "response": {}, "rate_limit": raw}
    with pytest.raises(ValueError, match=message):
        parse_partner_yaml(repr_yaml({"endpoints": [endpoint]}))


def repr_yaml(datapoint, **partner):
    import yaml

    return yaml.safe_dump({"partner": "p", **partner, "datapoints": [{"name": "d", "pattern": "static", **datapoint}]})


def test_partner_rules_and_costs_are_validated():
    endpoints = {"endpoints": [{"method": "GET", "path": "/x", "response": {}}]}
    with pytest.raises(ValueError, match="'only' takes endpoints"):
        parse_partner_yaml(repr_yaml(endpoints, rate_limits=[{"limit": 1, "per": 1, "only": "/x"}]))
    with pytest.raises(ValueError, match="must be a list"):
        parse_partner_yaml(repr_yaml(endpoints, rate_limits={"limit": 1, "per": 1}))
    with pytest.raises(ValueError, match=r"'only' names no endpoint: \['POST /x'\]"):
        parse_partner_yaml(repr_yaml(endpoints, rate_limits=[{"limit": 1, "per": 1, "only": "post /x"}]))
    for bad in (-1, 1.5, True, "size", "ip"):
        endpoints["endpoints"][0]["rate_limit_cost"] = bad
        with pytest.raises(ValueError, match="'rate_limit_cost'"):
            parse_partner_yaml(repr_yaml(endpoints))


def test_a_builder_save_keeps_the_rules_the_form_does_not_show():
    ep = {"method": "GET", "path": "/x", "response": {}}
    rules = [{"limit": 1, "per": 1}]
    old = repr_yaml({"endpoints": [{**ep, "rate_limit": rules, "rate_limit_cost": 2}]}, rate_limits=rules)
    merged = parse_partner_yaml(merge_unmanaged_fields(old, repr_yaml({"endpoints": [ep]})))
    endpoint = merged.datapoints[0].endpoints[0]
    assert merged.rate_limits == endpoint.rate_limit == rules and endpoint.rate_limit_cost == 2
    # requests_per_minute is in the form: removing it there removes it
    old = repr_yaml({"endpoints": [{**ep, "rate_limit": {"requests_per_minute": 1}}]})
    merged = parse_partner_yaml(merge_unmanaged_fields(old, repr_yaml({"endpoints": [ep]})))
    assert merged.datapoints[0].endpoints[0].rate_limit is None


# ---------------------------------------------------------------------------
# Over HTTP
# ---------------------------------------------------------------------------


class _Clock:
    now = T0

    def time(self):
        return self.now


@pytest.fixture
def clock(monkeypatch):
    clock = _Clock()
    monkeypatch.setattr(rl, "time", clock)
    return clock


def _app(tmp_path, rules, endpoints=""):
    (tmp_path / "partners" / "pms").mkdir(parents=True)
    (tmp_path / "partners" / "pms" / "partner.yaml").write_text(f"""\
partner: pms
rate_limits: {rules}
datapoints:
  - name: rates
    pattern: static
    endpoints:
      - {{method: GET, path: "/pms/hotels/{{hotel}}/rates", response: {{status: 200, body: {{ok: true}}}}}}
      - {{method: POST, path: /pms/bulk, response: {{status: 200, body: {{ok: true}}}}, rate_limit_cost: body.size}}
      - {{method: GET, path: /pms/slow, response: {{status: 200, body: {{ok: true}}}}, delay_ms: 200}}
{endpoints}""")
    return create_app(partners_dir=tmp_path / "partners", db_path=tmp_path / "t.db")


@pytest.fixture
def make(tmp_path, clock):
    clients = []

    def _make(rules, endpoints=""):
        client = TestClient(_app(tmp_path, rules, endpoints))
        client.__enter__()
        clients.append(client)
        return client

    yield _make
    for client in clients:
        client.__exit__(None, None, None)


def _statuses(client, paths, **kwargs):
    return [client.get(p, **kwargs).status_code for p in paths]


def test_partner_rule_is_shared_by_every_endpoint_and_only_narrows_it(make):
    client = make('[{limit: 2, per: 1m, only: ["GET /pms/hotels/{hotel}/rates", "POST /pms/bulk"]}]')
    assert _statuses(client, ["/pms/hotels/1/rates"]) == [200]
    assert client.post("/pms/bulk").status_code == 200
    assert _statuses(client, ["/pms/hotels/2/rates", "/pms/slow"]) == [429, 200]


@pytest.mark.parametrize(
    "by, first, second",
    [
        ("path.hotel", {"url": "/pms/hotels/1/rates"}, {"url": "/pms/hotels/2/rates"}),
        ("headers.X-Hotel", {"headers": {"x-hotel": "1"}}, {"headers": {"x-hotel": "2"}}),
        ("query.hotel", {"params": {"hotel": "1"}}, {"params": {"hotel": "2"}}),
        ("credential", {"headers": {"Authorization": "Bearer a"}}, {"headers": {"X-Api-Key": "b"}}),
        ("endpoint", {}, {"url": "/pms/slow"}),
    ],
)
def test_by_counts_each_value_apart(make, by, first, second):
    client = make(f"[{{limit: 1, per: 1m, by: {by}}}]")
    first, second = ({"url": "/pms/hotels/1/rates", **kw} for kw in (first, second))
    assert [client.get(**kw).status_code for kw in (first, second, first, second)] == [200, 200, 429, 429]


def test_requests_without_the_by_value_count_together(make):
    client = make("[{limit: 1, per: 1m, by: [credential, query.hotel, body.id]}]")
    assert _statuses(client, ["/pms/slow"] * 2) == [200, 429]
    by = client.get("/imnot/admin/rate-limits").json()[0]["by"]
    assert by == {"credential": None, "query.hotel": None, "body.id": None}


def test_by_body_and_ip(make):
    client = make("[{limit: 1, per: 1m, by: [ip, body.hotel.id]}]")
    codes = [client.post("/pms/bulk", json={"hotel": {"id": h}}).status_code for h in (1, 2, 1)]
    assert codes == [200, 200, 429]
    assert client.get("/imnot/admin/rate-limits").json()[0]["by"] == {"ip": "testclient", "body.hotel.id": "1"}


def test_sessions_count_apart_and_credentials_are_not_shown(make):
    client = make("[{limit: 1, per: 1m, by: [credential, headers.X-Client-Secret]}]")
    for session in ("a", "b"):
        headers = {"X-Imnot-Session": session, "Authorization": "Bearer topsecret", "X-Client-Secret": "hush"}
        assert _statuses(client, ["/pms/slow"] * 2, headers=headers) == [200, 429]
    report = client.get("/imnot/admin/rate-limits?session=a")
    assert len(report.json()) == 1 and "topsecret" not in report.text and "hush" not in report.text


def test_cost_comes_from_the_request(make):
    client = make("[{limit: 10, per: 1m, unit: cost}, {name: n, limit: 3, per: 1m}]")
    codes = [client.post("/pms/bulk", json={"size": s}).status_code for s in (6, 5, 4, "?")]
    assert codes == [200, 429, 200, 429]


def test_429_shape_headers_and_reset(make, clock):
    client = make("[{limit: 2, per: 1m, algorithm: fixed_window, headers: x-ratelimit}]")
    clock.now = T0 + 15
    ok = client.get("/pms/slow")
    assert ok.headers["X-RateLimit-Remaining"] == "1" and ok.headers["X-RateLimit-Limit"] == "2"
    client.get("/pms/slow")
    limited = client.get("/pms/slow")
    assert limited.status_code == 429 and limited.json() == {"detail": "Rate limit exceeded: 2 requests per minute"}
    assert limited.headers["Retry-After"] == "45" and limited.headers["X-RateLimit-Remaining"] == "0"
    assert limited.headers["X-RateLimit-Reset"] == str(int(T0) + 60)


@pytest.mark.parametrize(
    "headers, expected",
    [
        ("x-ratelimit-seconds", {"X-RateLimit-Reset": "60"}),
        ("ratelimit", {"RateLimit-Limit": "5", "RateLimit-Remaining": "4", "RateLimit-Reset": "60"}),
        ("ratelimit-structured", {"RateLimit-Policy": '"m";q=5;w=60', "RateLimit": '"m";r=4;t=60'}),
        ('{X-Quota: "{{used}}/{{limit}}", X-Until: "{{reset_iso}}"}', {"X-Quota": "1/5"}),
    ],
)
def test_header_styles(make, headers, expected):
    response = make(f"[{{name: m, limit: 5, per: 1m, headers: {headers}}}]").get("/pms/slow")
    assert (
        expected.items() <= dict(response.headers).items()
        or {k.lower(): v for k, v in expected.items()}.items() <= dict(response.headers).items()
    )


def test_single_header_styles_describe_the_tightest_rule(make):
    client = make(
        "[{name: s, limit: 2, per: 1s, headers: x-ratelimit}, {name: d, limit: 1000, per: 1d, headers: x-ratelimit}]"
    )
    assert client.get("/pms/slow").headers["X-RateLimit-Limit"] == "2"


def test_partner_shaped_rejection(make):
    client = make(
        '[{name: daily, limit: 1, per: 1m, retry_after: http-date, error: {status: 503, body: {code: "{{rule}}", '
        'left: "{{remaining}}"}, headers: {X-Why: quota}}}]'
    )
    client.get("/pms/slow")
    limited = client.get("/pms/slow")
    assert (limited.status_code, limited.json()) == (503, {"code": "daily", "left": 0})
    assert limited.headers["X-Why"] == "quota"
    assert parsedate_to_datetime(limited.headers["Retry-After"]).timestamp() == T0 + 60


def test_retry_after_can_be_left_out(make):
    client = make("[{limit: 1, per: 1m, retry_after: none}]")
    assert "Retry-After" not in [client.get("/pms/slow") for _ in range(2)][1].headers


def test_report_tells_whether_the_client_complied(make, clock):
    client = make("[{name: minute, limit: 2, per: 1m, enforce: false}, {name: hour, limit: 100, per: 1h}]")
    for t in (0, 1, 2, 100):
        clock.now = T0 + t
        assert client.get("/pms/slow").status_code == 200  # observed, never rejected
    minute, hour = client.get("/imnot/admin/rate-limits?partner=pms").json()
    assert (minute["status"], minute["requests"], minute["exceeded"], minute["peak"]) == ("exceeded", 4, 1, 3)
    assert minute["enforced"] is False and minute["peak_at"] == minute["exceeded_by"][0]["at"]
    assert minute["exceeded_by"][0]["request"] == "GET /pms/slow"
    assert (hour["status"], hour["peak"]) == ("ok", 4)
    assert client.delete("/imnot/admin/rate-limits").json()["cleared"] == 2
    assert client.get("/imnot/admin/rate-limits").json() == []


def test_report_counts_retries_that_did_not_wait(make, clock):
    client = make("[{limit: 1, per: 10s}]")
    for t in (0, 1, 5, 10.5):  # rejected at 1 and told to wait 9 s; came back at 5, and then in time
        clock.now = T0 + t
        client.get("/pms/slow")
    entry = client.get("/imnot/admin/rate-limits").json()[0]
    assert (entry["exceeded"], entry["early_retries"]) == (2, 1)


def test_python_client_assertion(make):
    client = make("[{name: m, limit: 2, per: 1m, by: path.hotel, enforce: false}]")
    imnot = ImnotClient("http://testserver")
    imnot._http = client
    session = imnot.session("s")
    with pytest.raises(AssertionError, match="nothing to check"):
        session.assert_within_rate_limits()
    _statuses(client, ["/pms/hotels/LIS/rates"] * 2, headers=session.headers)
    session.assert_within_rate_limits()
    _statuses(client, ["/pms/hotels/LIS/rates"], headers=session.headers)
    with pytest.raises(AssertionError, match=r"'m' \(2 requests per minute; path.hotel=LIS\): 1 of 3 .* peak 3 of 2"):
        session.assert_within_rate_limits("pms")
    session_b = imnot.session("other")
    assert session_b.rate_limits() == []
    imnot.reset_rate_limits(session="s")
    assert session.rate_limits() == []


def test_replacing_a_partner_starts_its_limits_again(make):
    client = make("[{limit: 1, per: 1m}]")
    text = client.get("/imnot/admin/partners/pms?format=yaml").text
    client.get("/pms/slow")
    client.post("/imnot/admin/partners?force=true", content=text.replace("limit: 1", "limit: 2"))
    assert _statuses(client, ["/pms/slow"] * 3) == [200, 200, 429]


async def _together(app, n):
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as api:
        return sorted(r.status_code for r in await asyncio.gather(*(api.get("/pms/slow") for _ in range(n))))


@pytest.mark.asyncio
@pytest.mark.parametrize("enforce, expected", [("true", [200, 200, 429]), ("false", [200, 200, 200])])
async def test_concurrency_over_http(tmp_path, enforce, expected):
    app = _app(tmp_path, f"[{{algorithm: concurrency, limit: 2, enforce: {enforce}}}]")
    assert await _together(app, 3) == expected
    assert await _together(app, 2) == [200, 200]  # every slot was given back
    assert app.state.rate_limiter.report()[0]["peak"] == 3


@pytest.mark.asyncio
async def test_leaky_bucket_slows_the_caller_down(tmp_path):
    app = _app(tmp_path, "[{algorithm: leaky_bucket, limit: 10, per: 1s, burst: 2}]")
    started = asyncio.get_running_loop().time()
    assert await _together(app, 4) == [200, 200, 200, 429]
    assert asyncio.get_running_loop().time() - started >= 0.39  # 0.2 s in the queue + delay_ms


def test_every_algorithm_loads():
    for algorithm in ALGORITHMS:
        _rule(algorithm=algorithm, limit=5)


def test_basic_auth_is_a_credential(make):
    client = make("[{limit: 1, per: 1m, by: credential}]")
    a, b = ({"Authorization": "Basic " + base64.b64encode(u).decode()} for u in (b"a:1", b"b:1"))
    assert [client.get("/pms/slow", headers=h).status_code for h in (a, b, a)] == [200, 200, 429]


def test_staying_within_a_sliding_window_is_enough_for_a_fixed_one_and_a_token_bucket():
    import random

    rng = random.Random(7)
    for _ in range(200):
        times = sorted(rng.uniform(0, 60) for _ in range(40))
        kept = [t for t, ok in zip(times, _run(_rule(limit=5), times)) if ok]
        for algorithm in ("fixed_window", "token_bucket"):
            assert all(_run(_rule(algorithm=algorithm, limit=5), kept)), algorithm
