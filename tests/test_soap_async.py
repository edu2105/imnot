"""The callback pattern in SOAP: a URL inside the XML, an acknowledgement of your own, and secrets in the journal."""

import time

import pytest
from fastapi.testclient import TestClient

from imnot.api.server import create_app
from imnot.engine import journal
from imnot.engine.patterns import push
from imnot.engine.templating import render
from imnot.loader.yaml_loader import parse_partner_yaml
from imnot.postman import build_postman_collection

YAML = """\
partner: sco
datapoints:
  - name: empty
    pattern: callback
    endpoints:
      - method: POST
        path: /sco/empty
        response: {body: "", callback_url_field: Envelope.Header.ReplyTo.Address, headers: {X-A: "{{request_id}}"}}
  - name: own
    pattern: callback
    endpoints:
      - method: POST
        path: /sco/own
        response:
          status: 200
          headers: {X-Missing: "{{body.nope}}", X-N: 1}
          body: <Ack For="{{body.Envelope.Header.MessageID}}" Id="{{request_id}}"/>
          callback_url_header: X-Reply
  - name: plain
    pattern: callback
    endpoints: [{method: POST, path: /sco/plain, response: {callback_url_field: reply.url}}]
"""


@pytest.fixture
def client(tmp_path):
    (tmp_path / "partners" / "sco").mkdir(parents=True)
    (tmp_path / "partners" / "sco" / "partner.yaml").write_text(YAML)
    with TestClient(create_app(partners_dir=tmp_path / "partners", db_path=tmp_path / "t.db")) as test_client:
        yield test_client


@pytest.fixture
def sent(monkeypatch):
    """The callbacks that would go out: (url, context)."""
    calls = []

    async def fire(**kwargs):
        calls.append((kwargs["callback_url"], kwargs["context"]))

    monkeypatch.setattr(push, "fire_callback", fire)
    return calls


def _envelope(address):
    return (
        f'<s:Envelope xmlns:s="u"><s:Header><MessageID Id="x">m&amp;1</MessageID><ReplyTo><Address A="1">{address}'
        "</Address></ReplyTo></s:Header><s:Body/></s:Envelope>"
    )


def test_an_empty_acknowledgement_and_a_url_inside_the_xml(client, sent):
    response = client.post("/sco/empty", content=_envelope("http://127.0.0.1:9/in"))
    assert (response.status_code, response.content) == (202, b"")
    ((url, context),) = sent
    assert url == "http://127.0.0.1:9/in"
    assert response.headers["x-a"] == context["request_id"]
    assert render("<R To='{{body.Envelope.Header.MessageID}}'/>", context) == "<R To='m&amp;1'/>"


def test_an_acknowledgement_of_your_own(client, sent):
    response = client.post("/sco/own", content=_envelope("x"), headers={"X-Reply": "http://127.0.0.1:9/"})
    assert response.status_code == 200
    assert response.text == f'<Ack For="m&amp;1" Id="{sent[0][1]["request_id"]}"/>'
    assert "x-missing" not in response.headers
    assert response.headers["x-n"] == "1"


def test_a_path_into_json_and_the_answer_as_always(client, sent):
    response = client.post("/sco/plain", json={"reply": {"url": "http://127.0.0.1:9/"}})
    assert response.json() == {"request_id": sent[0][1]["request_id"]}
    assert client.post("/sco/plain", json={"reply": {}}).status_code == 400


@pytest.mark.parametrize(
    "address",
    [
        "http://www.w3.org/2005/08/addressing/anonymous",
        "http://schemas.xmlsoap.org/ws/2004/08/addressing/role/anonymous",
    ],
)
def test_anonymous_is_not_an_address(client, sent, address):
    response = client.post("/sco/empty", content=_envelope(address))
    assert response.status_code == 422
    assert "in this same response" in response.json()["detail"]
    assert sent == []


def test_headers_must_be_a_mapping_and_postman_skips_paths():
    with pytest.raises(ValueError, match="'response.headers' must be a mapping"):
        parse_partner_yaml(YAML.replace('{X-Missing: "{{body.nope}}", X-N: 1}', "nope"))
    assert "ReplyTo" not in str(build_postman_collection([parse_partner_yaml(YAML)]))


# ---------------------------------------------------------------------------
# Secrets of a SOAP request in the journal
# ---------------------------------------------------------------------------


def test_secrets_in_xml_are_redacted(client):
    body = (
        '<Envelope><Security><UsernameToken wsu:Id="u">\n <Username>me</Username><wsse:Password Type="t">hush1'
        "</wsse:Password></UsernameToken></Security><apiKey><![CDATA[hu<sh2]]></apiKey>"
        '<Pos EchoToken="e-1" MessagePassword=\'hush3\' Id="7"/><EchoToken>e-2</EchoToken><Password/></Envelope>'
    )
    client.post("/sco/plain", content=body)
    recorded = client.get("/imnot/admin/requests").json()[0]["body"]
    assert "hush" not in recorded and "sh2" not in recorded
    for kept in ("<Username>me<", 'EchoToken="e-1"', "<EchoToken>e-2<", 'Id="7"', "<Password/>", "</apiKey>"):
        assert kept in recorded
    assert recorded.count(journal.REDACTED) == 3


@pytest.mark.parametrize(
    "piece", ["<token", "<a token", "<token>", " token=", "<token><![CDATA[", "token", "<a token='"]
)
def test_redacting_hostile_xml_is_fast(piece):
    started = time.monotonic()
    journal.redact_body(("<a " + piece * 65536)[:65536], "text/xml")
    assert time.monotonic() - started < 2


def test_a_truncated_secret_is_covered():
    assert "hush" not in journal.redact_body("<a><Password>hush", None)
    assert "hush" not in journal.redact_body("<a><Password><![CDATA[hush", None)
    assert "hush" not in journal.redact_body('<a Password="hush', None)
