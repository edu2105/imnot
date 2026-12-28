"""XML (and other text) in answers, requests, webhooks, uploads and payload files."""

import hashlib
import hmac
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from click.testing import CliRunner
from fastapi.testclient import TestClient

from imnot.api.server import create_app
from imnot.cli import cli
from imnot.engine.bodies import _parse_xml, body_response, parse_payload, xml_escape
from imnot.engine.session_store import SessionStore
from imnot.loader.yaml_loader import load_payload_files, parse_partner_yaml
from imnot.partners import write_payloads

YAML = """\
partner: xco
datapoints:
  - name: doc
    pattern: fetch
    endpoints: [{method: GET, path: /xco/doc, response: {status: 200}}]
  - name: soap
    pattern: fetch
    endpoints:
      - {method: POST, path: /xco/soap, response: {status: 200, headers: {content-type: text/xml, X-A: 1}}}
  - name: by-id
    pattern: fetch
    endpoints: [{method: GET, path: "/xco/docs/{id}", response: {payload_by: id}}]
  - name: list
    pattern: paginated
    pagination: {style: offset_limit, items_field: items}
    endpoints: [{method: GET, path: /xco/list, response: {status: 200}}]
  - name: echo
    pattern: static
    endpoints:
      - method: POST
        path: /xco/echo
        rate_limit: {limit: 2, per: 1h, by: body.Envelope.Body.Search.@Hotel, error: {status: 429, body: <Slow/>}}
        response: {status: 200, body: "<R q='{{body.Envelope.Body.Search.Text}}' m='{{body.nope}}'/>"}
  - name: csv
    pattern: static
    endpoints:
      - {method: GET, path: /xco/csv, response: {status: 200, headers: {Content-Type: text/csv}, body: "a,b\\n1,2\\n"}}
  - name: text
    pattern: static
    endpoints: [{method: GET, path: /xco/text, response: {status: 200, body: plain}}]
  - name: down
    pattern: static
    endpoints:
      - method: GET
        path: /xco/down
        fail: {status: 503, body: <Down/>}
        response: {status: 200, body: {}}
  - name: job
    pattern: polling
    endpoints:
      - step: 1
        method: POST
        path: /xco/jobs
        response: {status: 202, generates_id: true, id_header: Location, id_header_value: "/xco/jobs/{id}"}
      - step: 2
        method: GET
        path: /xco/jobs/{id}
        response:
          returns_payload: true
          headers: {Content-Type: text/xml}
          pending: {times: 1, body: <Pending/>}
  - name: hook
    pattern: callback
    webhook:
      signature: {scheme: github, secret: k}
  - name: hook-plain
    pattern: callback
    webhook: {headers: {Content-Type: text/xml}}
"""


@pytest.fixture
def client(tmp_path):
    folder = tmp_path / "partners" / "xco"
    folder.mkdir(parents=True)
    (folder / "partner.yaml").write_text(YAML)
    with TestClient(create_app(partners_dir=tmp_path / "partners", db_path=tmp_path / "t.db")) as test_client:
        yield test_client


def _upload(client, datapoint, content, **headers):
    return client.post(f"/imnot/admin/xco/{datapoint}/payload", content=content, headers=headers)


def test_an_uploaded_document_is_served_as_written(client):
    document = '<?xml version="1.0"?>\n<a b="1">\n  é &amp; <![CDATA[x < y]]>\n</a>\n'
    assert _upload(client, "doc", document.encode()).status_code == 200
    response = client.get("/xco/doc")
    assert (response.content, response.headers["content-type"]) == (document.encode(), "application/xml")


def test_the_content_type_and_other_headers_come_from_the_yaml(client):
    _upload(client, "soap", b"<a/>")
    response = client.post("/xco/soap")
    assert response.headers.get_list("content-type") == ["text/xml"]
    assert response.headers["x-a"] == "1"


def test_a_document_goes_out_in_the_encoding_it_came_in(client):
    document = '<?xml version="1.0" encoding="ISO-8859-1"?><a>Núñez</a>'.encode("latin-1")
    _upload(client, "doc", document)
    assert client.get("/xco/doc").content == document


def test_a_json_payload_with_xml_in_each_entry(client):
    client.post("/imnot/admin/xco/by-id/payload", json={"1": "<a/>", "2": {"b": 1}})
    assert client.get("/xco/docs/1").text == "<a/>"
    assert client.get("/xco/docs/2").json() == {"b": 1}


def test_where_xml_does_not_fit_the_upload_says_so(client):
    assert _upload(client, "by-id", b"<a/>").status_code == 422
    assert _upload(client, "list", b"<a/>").status_code == 422
    assert _upload(client, "doc", b"{broken").status_code == 400
    assert _upload(client, "doc", b"<a>\xff</a>").status_code == 400
    assert _upload(client, "doc", b"[" * 200_000).status_code == 400


def test_a_soap_request_is_read_and_its_values_are_escaped(client):
    def call(hotel):
        return client.post(
            "/xco/echo",
            content=f'<s:Envelope xmlns:s="urn:s"><s:Body><Search Hotel="{hotel}"><Text>&lt;A&amp;B\'s&gt;</Text>'
            "</Search></s:Body></s:Envelope>",
        )

    assert call("H1").text == "<R q='&lt;A&amp;B&#x27;s&gt;' m=''/>"
    assert [call("H1").status_code, call("H1").status_code, call("H2").status_code] == [200, 429, 200]
    assert call("H1").text == "<Slow/>"


def test_an_unreadable_request_leaves_the_placeholders_empty(client):
    assert client.post("/xco/echo", content="<open>").text == "<R q='' m=''/>"


def test_other_text_needs_a_content_type(client):
    response = client.get("/xco/csv")
    assert (response.text, response.headers["content-type"]) == ("a,b\n1,2\n", "text/csv")
    assert client.get("/xco/text").json() == "plain"


def test_failures_and_jobs_answer_xml(client):
    assert client.get("/xco/down").text == "<Down/>"
    _upload(client, "job", b"<Done/>")
    job = client.post("/xco/jobs").headers["location"]
    assert client.get(job).text == "<Pending/>"
    done = client.get(job)
    assert (done.text, done.headers["content-type"]) == ("<Done/>", "text/xml")


def test_webhooks_send_xml_and_sign_those_bytes(client):
    received = []

    class Receiver(BaseHTTPRequestHandler):
        def do_POST(self):
            received.append((self.headers, self.rfile.read(int(self.headers["Content-Length"]))))
            self.send_response(200)
            self.end_headers()

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Receiver)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{server.server_port}/"
        for datapoint in ("hook", "hook-plain"):
            _upload(client, datapoint, b"<Event Id='{{request_id}}'/>")
            fired = client.post(f"/imnot/admin/xco/{datapoint}/callback/fire", json={"url": url, "request_id": "e&1"})
            assert fired.json()["status"] == "delivered"
    finally:
        server.shutdown()
        server.server_close()
    (headers, body), (plain_headers, _) = received
    assert body == b"<Event Id='e&amp;1'/>"
    assert headers["Content-Type"] == "application/xml"
    assert headers["X-Hub-Signature-256"] == "sha256=" + hmac.new(b"k", body, hashlib.sha256).hexdigest()
    assert plain_headers.get_all("Content-Type") == ["text/xml"]


# ---------------------------------------------------------------------------
# Reading XML
# ---------------------------------------------------------------------------


def test_the_shape_of_a_read_document():
    text = '<n:a xmlns:n="u" xmlns="v" n:k="1"><b>x</b><b/><b>z</b><c d="2"> t </c><e><f>1</f></e></n:a>'
    assert _parse_xml(text) == {
        "a": {"@k": "1", "b": ["x", "", "z"], "c": {"@d": "2", "#text": "t"}, "e": {"f": "1"}},
    }


@pytest.mark.parametrize("text", ["<a>", "<a/><b/>", '<!DOCTYPE a [<!ENTITY x "y">]><a>&x;</a>', "<a>&x;</a>"])
def test_broken_documents_and_dtds_are_not_read(text):
    with pytest.raises(ValueError):
        _parse_xml(text)


@pytest.mark.parametrize(
    "raw, content_type, expected",
    [
        ("\ufeff<a>é</a>".encode(), None, "<a>é</a>"),
        ("<a>é</a>".encode("utf-16"), None, "<a>é</a>"),
        ("<a>é</a>".encode("latin-1"), "text/xml; charset=ISO-8859-1", "<a>é</a>"),
        ("<a>é</a>".encode(), "text/xml; charset=nonsense", "<a>é</a>"),
        (b'"<a/>"', None, "<a/>"),
    ],
)
def test_the_encodings_of_an_upload(raw, content_type, expected):
    assert parse_payload(raw, content_type) == expected


def test_a_character_the_encoding_lacks():
    assert b"&#8364;" in body_response(200, '<?xml version="1.0" encoding="latin-1"?><a>€</a>').body
    assert body_response(200, "€", {"Content-Type": "text/plain; charset=latin-1"}).body == b"?"


def test_a_json_content_type_keeps_text_as_json():
    assert body_response(200, "<a/>", {"Content-Type": "application/problem+json"}).body == b'"<a/>"'


def test_values_inside_xml():
    assert [xml_escape(v) for v in (None, 3, True, '"<&')] == ["", "3", "true", "&quot;&lt;&amp;"]


# ---------------------------------------------------------------------------
# Files and the CLI
# ---------------------------------------------------------------------------


def test_payload_files(tmp_path):
    partner = parse_partner_yaml(YAML)
    (tmp_path / "doc.xml").write_text("<a/>")
    (tmp_path / "soap.json").write_text("{}")
    (tmp_path / "soap.xml").write_text("<a/>")
    (tmp_path / "job.xml").write_text("not xml")
    (tmp_path / "notes.txt").write_text("ignored")
    payloads, problems = load_payload_files(partner, tmp_path)
    assert payloads == {"doc": "<a/>", "soap": {}}
    assert len(problems) == 2
    assert problems[0].startswith("payloads/job.xml: invalid XML")
    assert "keep one" in problems[1]


def test_replacing_the_payloads_of_a_partner_removes_xml_files(tmp_path):
    (tmp_path / "payloads").mkdir()
    (tmp_path / "payloads" / "doc.xml").write_text("<a/>")
    write_payloads(tmp_path, {"doc": {"a": 1}})
    assert [p.name for p in (tmp_path / "payloads").iterdir()] == ["doc.json"]


def test_payload_set_and_get(tmp_path):
    document, db = tmp_path / "doc.xml", str(tmp_path / "t.db")
    document.write_text("<a>é</a>", encoding="utf-8")
    store = SessionStore(tmp_path / "t.db")
    store.init()
    store.close()
    CliRunner().invoke(cli, ["payload", "set", "xco", "doc", str(document), "--db", db], catch_exceptions=False)
    result = CliRunner().invoke(cli, ["payload", "get", "xco", "doc", "--db", db])
    assert result.output.endswith("\n<a>é</a>\n")


def test_fetch_headers_must_be_a_mapping():
    with pytest.raises(ValueError, match="'response.headers' must be a mapping"):
        parse_partner_yaml(YAML.replace("{content-type: text/xml, X-A: 1}", "nope"))
