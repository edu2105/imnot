"""Generated entities: values, payloads, variants and where they are stored."""

from datetime import date, datetime, timedelta, timezone

import pytest
import yaml
from fastapi.testclient import TestClient

from imnot.api.server import create_app
from imnot.client import ImnotClient, ImnotError
from imnot.engine.entities import generate, parse_entities
from imnot.loader.yaml_loader import parse_partner_yaml
from imnot.partners import merge_unmanaged_fields

_YAML = """\
partner: pms
datapoints:
  - name: detail
    pattern: fetch
    endpoints: [{method: GET, path: "/pms/reservations/{id}", response: {status: 200, payload_by: id}}]
  - name: list
    pattern: paginated
    pagination: {style: offset_limit, items_field: items}
    endpoints: [{method: GET, path: /pms/reservations, response: {status: 200}}]
  - name: latest
    pattern: fetch
    endpoints: [{method: GET, path: /pms/latest, response: {status: 200}}]
entities:
  reservation:
    values:
      id: "R-{{digits(10)}}"
      guest: "{{first_name}} {{last_name}}"
      nights: "{{int(1, 7)}}"
      check_in: "{{today(+10d)}}"
      check_out: "{{date(check_in, nights)}}"
      rate: "{{decimal(80, 90)}}"
      total: "{{multiply(rate, nights)}}"
      status: CONFIRMED
    payloads:
      detail: {id: "{{id}}", guest: {name: "{{guest}}"}, stay: ["{{check_in}}", "{{check_out}}"], nights: "{{nights}}"}
      list: {ref: "{{id}}", status: "{{status}}", event: "{{request_id}}"}
      latest: {id: "{{id}}", text: "{{nights}} nights, {{status}}"}
    variants:
      cancelled: {status: CANCELLED}
      long: {nights: "{{int(30, 40)}}"}
"""
ENTITY = parse_partner_yaml(_YAML, strict=True).entities["reservation"]
URL = "/imnot/admin/partners/pms/entities/reservation"


@pytest.fixture
def client(tmp_path):
    (tmp_path / "partners" / "pms").mkdir(parents=True)
    (tmp_path / "partners" / "pms" / "partner.yaml").write_text(_YAML)
    with TestClient(create_app(partners_dir=tmp_path / "partners", db_path=tmp_path / "t.db")) as c:
        yield c


def test_values_are_consistent_and_keep_their_type():
    item = generate(ENTITY, "s")
    v = item.values
    assert isinstance(v["nights"], int) and 1 <= v["nights"] <= 7
    check_in, check_out = (date.fromisoformat(v[k]) for k in ("check_in", "check_out"))
    assert (check_out - check_in).days == v["nights"]
    assert abs((check_in - datetime.now(timezone.utc).date()).days - 10) <= 1
    assert v["total"] == pytest.approx(v["rate"] * v["nights"], abs=0.01)
    assert item.payloads["detail"]["nights"] == v["nights"]
    assert item.payloads["latest"]["text"] == f"{v['nights']} nights, CONFIRMED"
    assert item.payloads["list"]["event"] == "{{request_id}}"  # rendered when the webhook is sent


def test_a_seed_repeats_the_entity_and_an_override_changes_only_what_depends_on_it():
    first = generate(ENTITY, "s")
    assert generate(ENTITY, "s") == first and generate(ENTITY, "other").values["id"] != first.values["id"]
    longer = generate(ENTITY, "s", {"nights": 9}).values
    changed = {k for k in longer if longer[k] != first.values[k]}
    assert changed == {"nights", "check_out", "total"}
    assert generate(ENTITY, "s", variant="cancelled").values == {**first.values, "status": "CANCELLED"}
    assert generate(ENTITY, "s", {"nights": 2}, "long").values["nights"] == 2  # what the caller gives wins
    assert generate(ENTITY, "s", {"guest": "{{uuid}}"}).values["guest"] == "{{uuid}}"


@pytest.mark.parametrize(
    "template, check",
    [
        ("{{uuid}}", lambda v: len(v) == 36),
        ("{{letters(4)}}", lambda v: len(v) == 4 and v.isupper()),
        ("{{choice(LIS01, OPO02)}}", lambda v: v in ("LIS01", "OPO02")),
        ("{{email}}", lambda v: v.endswith("@example.com")),
        ("{{now(-2h)}}", lambda v: v.endswith("Z") and len(v) == 20),
        ("{{date(2027-01-31, 1w)}}", lambda v: v == "2027-02-07"),
        ("{{date(2027-01-31T23:00:00Z, +2h)}}", lambda v: v == "2027-02-01T01:00:00Z"),
        ("{{today}}", lambda v: abs(date.fromisoformat(v) - datetime.now(timezone.utc).date()) <= timedelta(1)),
        (date(2027, 1, 31), lambda v: v == "2027-01-31"),
        ([1, {"a": "x{{int(5, 5)}}"}], lambda v: v == [1, {"a": "x5"}]),
    ],
)
def test_generators(template, check):
    entity = parse_entities({"e": {"values": {"v": template}, "payloads": {"d": "{{v}}"}}}, "x", {"d": False})["e"]
    assert check(generate(entity, "s").payloads["d"])


@pytest.mark.parametrize(
    "change, message",
    [
        ({"values": {}}, "'values' is required"),
        ({"values": {"request_id": 1}}, "cannot be named 'request_id'"),
        ({"values": {"a-b": 1}}, "cannot be named"),
        ({"values": {"a": "{{nope}}"}}, "unknown 'nope'"),
        ({"values": {"a": "{{b}}", "b": 1}}, "not a value defined above it"),
        ({"values": {"a": "{{digits}}"}}, r"cannot use \{\{digits\}\}"),
        ({"values": {"a": "{{digits(1000)}}"}}, "from 1 to 100"),
        ({"values": {"a": "{{int(5, 1)}}"}}, "cannot use"),
        ({"values": {"a": "{{today(soon)}}"}}, "cannot use"),
        ({"values": {"a": "{{uuid(1)}}"}}, "no arguments"),
        ({"values": {"a": "{{choice()}}"}}, "at least one option"),
        ({"values": {"a": True, "b": "{{multiply(a, 2)}}"}}, "'a' is not a number"),
        ({"values": {"a": "{{int(1.5, 2)}}"}}, "'1.5' is not a whole number"),
        ({"values": {"a": 3, "b": "{{date(a, 1)}}"}}, "'a' is not a date"),
        ({"key": "z"}, "'key' must be one of"),
        ({"key": ["a"]}, "'key' must be one of"),
        ({"payloads": {}}, "'payloads' is required"),
        ({"payloads": {"zz": {}}}, "not a datapoint with a payload"),
        ({"payloads": {"d": {"x": "{{guset}}"}}}, "uses \\['guset'\\]"),
        ({"payloads": {"l": []}}, "one item of the list"),
        ({"variants": {"v": 1}}, "'variants' must be"),
        ({"variants": {"v": {"z": 1}}}, "changes \\['z'\\]"),
        ({"variants": {"v": {"a": "{{nope}}"}}}, "variant 'v'"),
        ({"extra": 1}, "must be a mapping with keys"),
    ],
)
def test_bad_entities_are_load_errors(change, message):
    spec = {"values": {"a": 1}, "payloads": {"d": {"a": "{{a}}"}}, **change}
    with pytest.raises(ValueError, match=message):
        parse_entities({"e": spec}, "x", {"d": False, "l": True})


def test_entities_must_be_a_mapping_with_valid_names():
    for bad in ([], {}, "reservation"):
        with pytest.raises(ValueError, match="'entities' must be a mapping"):
            parse_entities(bad, "x", {})
    with pytest.raises(ValueError, match="the name must be"):
        parse_entities({"a/b": {}}, "x", {})


def test_values_can_copy_others_and_webhook_placeholders_survive_inside_text():
    spec = {"values": {"id": "{{digits(3)}}", "ref": "{{id}}"}, "payloads": {"d": "{{ref}}/{{request_id}}"}}
    item = generate(parse_entities({"e": spec}, "x", {"d": False})["e"], "s")
    assert item.values["ref"] == item.values["id"]
    assert item.payloads["d"] == item.values["id"] + "/{{request_id}}"


def test_a_bad_session_id_is_refused(client):
    assert client.post(URL, headers={"X-Imnot-Session": "a b"}).status_code == 400


def test_every_payload_talks_about_the_same_entity(client):
    r = client.post(URL)
    assert r.status_code == 201
    (item,) = r.json()["items"]
    rid = item["values"]["id"]
    assert client.get(f"/pms/reservations/{rid}").json() == item["payloads"]["detail"]
    assert client.get("/pms/reservations").json()["items"][0]["ref"] == rid
    assert client.get("/pms/latest").json()["id"] == rid


def test_new_entities_are_added_and_a_changed_one_is_replaced(client):
    client.post(URL, json={"seed": "a"})
    items = client.post(URL, json={"seed": 7, "count": 3}).json()["items"]
    assert [i["seed"] for i in items] == ["7-1", "7-2", "7-3"]
    client.post(URL, json={"seed": "7-2", "variant": "cancelled"})
    listed = client.get("/pms/reservations").json()["items"]
    assert [i["status"] for i in listed] == ["CONFIRMED", "CONFIRMED", "CANCELLED", "CONFIRMED"]
    assert all(client.get(f"/pms/reservations/{i['ref']}").status_code == 200 for i in listed)


@pytest.mark.parametrize(
    "path, content, status",
    [
        (URL, b"{bad", 400),
        (URL, b"[]", 400),
        (URL, b'{"n": 1}', 400),
        (URL, b'{"count": 0}', 422),
        (URL, b'{"count": 1001}', 422),
        (URL, b'{"seed": []}', 422),
        (URL, b'{"values": [1]}', 422),
        (URL, b'{"variant": 1}', 422),
        (URL, b'{"variant": "nope"}', 422),
        (URL, b'{"values": {"nope": 1}}', 422),
        (URL, b'{"values": {"nights": "x"}}', 422),
        (URL.replace("pms", "zz"), b"", 404),
        (URL + "x", b"", 404),
    ],
)
def test_bad_requests_store_nothing(client, path, content, status):
    assert client.post(path, content=content).status_code == status
    assert client.get("/pms/latest").status_code == 404


def test_python_client(client):
    imnot = ImnotClient("http://testserver")
    imnot._http = client
    session = imnot.session("s1")
    booking = session.create("pms", "reservation", guest="Ana Silva")
    assert booking["guest"] == "Ana Silva" and dict(booking)["status"] == "CONFIRMED" and len(booking) == 8
    changed = booking.update("cancelled").update(nights=9)
    assert (changed["id"], changed["guest"], changed["status"], changed["nights"]) == (
        booking["id"],
        "Ana Silva",
        "CANCELLED",
        9,
    )
    assert client.get("/pms/latest", headers=session.headers).json()["text"] == "9 nights, CANCELLED"
    assert client.get("/pms/latest").status_code == 404  # only in the session
    assert booking.seed in repr(booking)
    with pytest.raises(ImnotError, match="no variant 'gone'"):
        booking.update("gone")


def test_a_builder_save_keeps_the_entities():
    new = yaml.safe_load(_YAML)
    del new["entities"]
    assert parse_partner_yaml(merge_unmanaged_fields(_YAML, yaml.safe_dump(new))).entities == {"reservation": ENTITY}


def test_values_are_escaped_inside_an_xml_payload():
    partner = parse_partner_yaml(
        """\
partner: xco
datapoints:
  - name: doc
    pattern: fetch
    endpoints: [{method: GET, path: /xco/doc, response: {status: 200}}]
entities:
  booking:
    values: {id: "R-1", guest: Ana, nights: 2}
    payloads: {doc: '<R id="{{id}}" n="{{nights}}">{{guest}} {{request_id}}</R>'}
"""
    )
    item = generate(partner.entities["booking"], "s", {"guest": "Smith & <Sons>"})
    assert item.payloads["doc"] == '<R id="R-1" n="2">Smith &amp; &lt;Sons&gt; {{request_id}}</R>'
