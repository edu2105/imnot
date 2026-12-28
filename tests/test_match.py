"""``match:``: several endpoints on one method and path."""

import json

import pytest
from click.testing import CliRunner
from fastapi.testclient import TestClient

from imnot.api.server import create_app
from imnot.cli import cli
from imnot.engine.matching import describe, holds, parse_match
from imnot.loader.yaml_loader import parse_partner_yaml
from imnot.partners import merge_unmanaged_fields

HEAD = "partner: mco\ndatapoints:\n"


def _static(name, answer, match=None, path="/mco/rpc", more=""):
    condition = f"match: {json.dumps(match)}, " if match is not None else ""
    return (
        f"  - name: {name}\n    pattern: static\n    endpoints:\n"
        f"      - {{method: POST, path: {path}, {condition}{more}response: {{status: 200, body: {{is: {answer}}}}}}}\n"
    )


A = _static("a", "a", "body.a")
B = _static("b", "b", {"body.type": ["b", 2], "headers.X-V": True})
REST = _static("rest", "rest")


class App:
    def __init__(self, tmp_path):
        self.dir = tmp_path / "partners"
        self.write(HEAD + A + B + REST)
        self.client = TestClient(create_app(partners_dir=self.dir, db_path=tmp_path / "t.db"))

    def write(self, text, partner="mco"):
        (self.dir / partner).mkdir(parents=True, exist_ok=True)
        (self.dir / partner / "partner.yaml").write_text(text)

    def reload(self, text):
        self.write(text)
        return self.client.post("/imnot/admin/reload").json()

    def ask(self, body, path="/mco/rpc", **headers):
        response = self.client.post(path, json=body, headers=headers)
        return response.json().get("is", response.status_code)


@pytest.fixture
def app(tmp_path):
    app = App(tmp_path)
    with app.client:
        yield app


def test_the_request_decides_who_answers(app):
    assert app.ask({"a": 0}) == "a"
    assert app.ask({"type": "b"}, **{"X-V": "true"}) == "b"
    assert app.ask({"type": 2}, **{"X-V": '"true"'}) == "b"
    assert app.ask({"type": "b"}) == "rest"
    assert app.ask({"a": None}) == "rest"
    assert app.ask([1]) == "rest"
    assert app.ask({"a": 1}, path="/mco/rpc/") == "a"


def test_the_first_match_of_the_file_wins_also_after_a_reload(app):
    second = _static("second", "second", "body.b")
    app.reload(HEAD + REST + A + second)
    assert app.ask({"a": 1, "b": 1}) == "a"
    result = app.reload(HEAD + REST + second + A)
    assert result["conflicts"] == []
    assert app.ask({"a": 1, "b": 1}) == "second"
    assert app.ask({}) == "rest"


def test_a_reload_changes_the_answer_removes_and_adds(app):
    result = app.reload(HEAD + A.replace("is: a", "is: new") + REST)
    assert "POST /mco/rpc when body.type is b or 2 and headers.X-V is true" in result["removed"]
    assert (app.ask({"a": 1}), app.ask({"type": "b"}, **{"X-V": "true"})) == ("new", "rest")
    assert app.reload(HEAD + A.replace("is: a", "is: newer") + REST)["removed"] == []
    assert app.ask({"a": 1}) == "newer"


def test_from_shared_to_plain_and_back(app):
    app.reload(HEAD + REST)
    assert app.ask({"a": 1}) == "rest"
    app.reload(HEAD + REST + A)
    assert (app.ask({"a": 1}), app.ask({})) == ("a", "rest")
    app.reload(HEAD + _static("other", "x", path="/mco/other"))
    assert app.ask({"a": 1}) == 404


def test_when_nothing_matches_the_answer_says_what_would(app):
    app.reload(HEAD + A)
    response = app.client.post("/mco/rpc", json={})
    assert response.status_code == 404
    assert response.json()["detail"].endswith("They match: body.a")


def test_the_journal_and_the_metrics_name_the_datapoint(app):
    app.ask({"a": 1})
    app.ask({})
    assert [r["datapoint"] for r in app.client.get("/imnot/admin/requests").json()] == ["rest", "a"]


def test_failures_and_limits_count_apart(app):
    app.reload(
        HEAD
        + _static("fa", "a", "body.fa", more="fail: {status: 503, first_n: 1}, ")
        + _static("fb", "b", "body.fb", more="fail: {status: 503, first_n: 1}, ")
        + _static("la", "a", "body.la", more="rate_limit: {limit: 1, per: 1h}, ")
        + _static("lb", "b", "body.lb", more="rate_limit: {limit: 1, per: 1h}, ")
    )
    for kind in ("fa", "fb"):
        statuses = [app.client.post("/mco/rpc", json={kind: 1}).status_code for _ in range(2)]
        assert statuses == [503, 200]
    assert [app.client.post("/mco/rpc", json={k: 1}).status_code for k in ("la", "lb", "la")] == [200, 200, 429]


def test_a_callback_and_a_job_can_share_the_url(app):
    app.reload(
        HEAD
        + "  - name: hook\n    pattern: callback\n    endpoints:\n"
        + "      - {method: POST, path: /mco/rpc, match: body.url, response: {callback_url_field: url}}\n"
        + "  - name: job\n    pattern: polling\n    endpoints:\n"
        + "      - {step: 1, method: POST, path: /mco/rpc, match: body.job, "
        + "response: {generates_id: true, id_body_field: id}}\n"
        + '      - {step: 2, method: GET, path: "/mco/jobs/{id}", response: {returns_payload: true}}\n'
    )
    app.client.post("/imnot/admin/mco/job/payload", json={"done": True})
    app.client.post("/imnot/admin/mco/hook/payload", json={})
    job = app.client.post("/mco/rpc", json={"job": 1}).json()["id"]
    assert app.client.get(f"/mco/jobs/{job}").json() == {"done": True}
    fired = app.client.post("/mco/rpc", json={"url": "http://127.0.0.1:9/"})
    assert fired.status_code == 202
    assert "request_id" in fired.json()


def test_another_partner_cannot_join_the_url(app):
    app.write(HEAD.replace("mco", "other") + _static("z", "z", "body.z"), partner="other")
    app.write(HEAD.replace("mco", "plain") + _static("z", "z"), partner="plain")
    result = app.client.post("/imnot/admin/reload").json()
    assert len(result["conflicts"]) == 2
    assert app.ask({"z": 1}) == "rest"
    output = CliRunner().invoke(cli, ["validate", "--partners-dir", str(app.dir)]).output
    assert output.count("Route conflict") == 2


def test_validate_and_routes_know_shared_urls(app):
    result = CliRunner().invoke(cli, ["validate", "--partners-dir", str(app.dir)])
    assert result.exit_code == 0, result.output
    routes = CliRunner().invoke(cli, ["routes", "--partners-dir", str(app.dir)]).output
    assert "/mco/rpc when body.a" in routes
    assert "/mco/rpc when nothing else matches" in routes


def test_a_variant_does_not_join_a_plain_route_of_another_partner(app):
    app.reload(HEAD + _static("own", "own"))
    app.write(HEAD.replace("mco", "other") + _static("z", "z", "body.z"), partner="other")
    assert len(app.client.post("/imnot/admin/reload").json()["conflicts"]) == 1


def test_replacing_the_partner_through_the_api(app):
    text = HEAD + _static("only", "only", "body.o")
    assert app.client.post("/imnot/admin/partners?force=true", content=text).json()["routes_conflicts"] == []
    assert (app.ask({"o": 1}), app.ask({"a": 1})) == ("only", 404)


@pytest.mark.parametrize(
    "raw", [{}, [], 3, "a.b", "body", "body.{{x}}", ["body.a", 1], {"body.a": None}, {"body.a": []}]
)
def test_a_wrong_match_is_refused(raw):
    with pytest.raises(ValueError):
        parse_match(raw)
    with pytest.raises(ValueError, match="POST /mco/rpc"):
        parse_partner_yaml(HEAD + _static("a", "a", raw))


@pytest.mark.parametrize("twice", [A + A.replace("name: a", "name: a2"), A + REST + REST.replace("rest", "rest2")])
def test_two_endpoints_cannot_match_the_same(twice):
    with pytest.raises(ValueError, match="two endpoints answer"):
        parse_partner_yaml(HEAD + twice)


def test_an_object_is_there_but_equals_nothing():
    assert holds(parse_match("body.a"), {"body": {"a": {"b": 1}}})
    assert not holds(parse_match({"body.a": "x"}), {"body": {"a": {"b": 1}}})
    assert describe(parse_match(["query.x", "path.id"])) == "query.x and path.id"


def test_the_builder_keeps_it():
    saved = merge_unmanaged_fields(HEAD + A, HEAD + _static("a", "a"))
    assert parse_partner_yaml(saved).datapoints[0].endpoints[0].match == {"body.a": None}
