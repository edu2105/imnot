"""imnot import openapi: what each part of a document becomes, and that the mock answers."""

import json

import httpx
import pytest
import yaml
from click.testing import CliRunner
from fastapi.testclient import TestClient

from imnot import cli as cli_module
from imnot.api.server import create_app
from imnot.cli import cli
from imnot.loader.yaml_loader import parse_partner_yaml
from imnot.openapi_import import OpenAPIError, convert, parse_document

SPEC = """\
openapi: 3.0.3
info: {title: Harbour PMS, version: 2}
servers: [{url: "https://{region}.harbour.example/api/v1/", variables: {region: {default: eu}}}]
paths:
  /reservations/{reservation-id}:
    parameters:
      - {name: reservation-id, in: path, required: true, schema: {type: string}, example: R-1}
    get:
      operationId: getReservation
      summary: "<b>One</b> reservation\\nmore text"
      tags: [Reservations]
      responses: {200: {content: {application/json: {schema: {$ref: "#/components/schemas/Reservation"}}}}}
    delete:
      operationId: cancelReservation
      responses: {204: {description: gone}, 429: {description: slow down}}
  /reservations/search:
    get:
      responses: {200: {content: {application/json: {example: {found: 3}}}}}
  /reservations:
    get:
      operationId: listReservations
      parameters:
        - {name: offset, in: query, schema: {type: integer, minimum: 0}}
        - {name: limit, in: query, schema: {type: integer, minimum: 1, maximum: 100}}
      responses:
        200:
          content:
            application/json:
              schema:
                type: object
                properties:
                  items: {type: array, items: {$ref: "#/components/schemas/Reservation"}}
                  total: {type: integer}
                  offset: {type: integer}
    post:
      operationId: createReservation
      parameters:
        - {name: X-Hotel, in: header, required: true, schema: {type: string, pattern: "^H[0-9]+$"}}
      requestBody: {content: {application/json: {schema: {$ref: "#/components/schemas/Reservation"}}}}
      callbacks:
        reservationUpdated:
          "{$request.body#/url}":
            post: {requestBody: {content: {application/json: {example: {event: updated}}}}, responses: {}}
      responses: {"201": {content: {application/json: {schema: {$ref: "#/components/schemas/Reservation"}}}}}
  /hotels/{hotelId}/exports:
    post:
      operationId: startExport
      responses: {202: {headers: {Location: {schema: {type: string}}}}}
  /hotels/{hotelId}/exports/{exportId}:
    head: {responses: {200: {description: running}, 201: {description: done}}}
    get: {responses: {200: {content: {application/json: {example: {rows: 7}}}}}}
  /reservations/{id}/pdf:
    get: {responses: {200: {content: {application/pdf: {}}}}}
webhooks:
  reservationCreated:
    post: {requestBody: {content: {application/json: {schema: {$ref: "#/components/schemas/Reservation"}}}}}
components:
  securitySchemes:
    oauth: {type: oauth2, flows: {clientCredentials: {tokenUrl: "https://eu.harbour.example/oauth/token"}}}
  schemas:
    Reservation:
      type: object
      required: [guest, nights]
      properties:
        id: {type: string, example: R-1}
        guest: {type: string, maxLength: 3}
        nights: {type: integer, minimum: 2}
        checkIn: {type: string, format: date}
        status: {type: string, enum: [CONFIRMED, CANCELLED]}
        notes: {type: string, nullable: true}
        password: {type: string, writeOnly: true}
        parent: {$ref: "#/components/schemas/Reservation"}
"""
RESERVATION = {
    "id": "R-1",
    "guest": "gue",
    "nights": 2,
    "checkIn": "2027-01-31",
    "status": "CONFIRMED",
    "notes": "notes",
}


def _convert(text=SPEC, *args, **kwargs):
    found = convert(parse_document(text), *args, **kwargs)
    return found, {dp.name: dp for dp in parse_partner_yaml(found.yaml_text, strict=True).datapoints}


def _one(operation, path="/x", method="get", **root):
    """A document with one operation → its only datapoint and payload."""
    doc = {"openapi": "3.1.0", "paths": {path: {method: operation}}, **root}
    found = convert(doc, "p")
    dp = parse_partner_yaml(found.yaml_text, strict=True).datapoints[0]
    return dp, found.payloads.get(dp.name)


def _answers(schema, **extra):
    return {"responses": {"200": {"content": {"application/json": {"schema": schema, **extra}}}}}


@pytest.fixture
def imported(tmp_path, monkeypatch):
    """SPEC, imported with the command into an empty project."""
    monkeypatch.chdir(tmp_path)
    (tmp_path / "spec.yaml").write_text(SPEC)
    result = CliRunner().invoke(cli, ["import", "openapi", "spec.yaml", "--validate"])
    assert result.exit_code == 0, result.output
    return tmp_path, result


def test_each_operation_gets_its_pattern():
    found, dps = _convert()
    assert found.partner == "harbour-pms"
    assert {name: dp.pattern for name, dp in dps.items()} == {
        "oauth-token": "oauth",
        "start-export": "polling",
        "list-reservations": "paginated",
        "create-reservation": "fetch",
        "get-reservations-search": "fetch",
        "get-reservation": "fetch",
        "cancel-reservation": "static",
        "reservation-created": "callback",
        "reservation-updated": "callback",
    }
    assert dps["get-reservation"].description == "One reservation"
    assert found.payloads["get-reservation"] == {"R-1": RESERVATION}
    assert found.payloads["list-reservations"] == [RESERVATION]
    assert found.payloads["reservation-created"] == RESERVATION
    assert found.payloads["reservation-updated"] == {"event": "updated"}
    notes = "\n".join(found.notes)
    for text in ("application/pdf", "do not include offset", "429", "2 webhook(s)"):
        assert text in notes


def test_the_imported_mock_answers(imported):
    folder, result = imported
    assert "9 endpoint(s) in 9 datapoint(s)" in result.output
    headers = {"X-Hotel": "H1"}
    with TestClient(create_app(partners_dir=folder / "partners", db_path=folder / "t.db")) as client:
        assert client.post("/oauth/token").json()["token_type"] == "Bearer"
        assert client.get("/api/v1/reservations/search").json() == {"found": 3}  # not taken for an id
        assert client.get("/api/v1/reservations/R-1").json() == RESERVATION
        assert client.get("/api/v1/reservations").json() == {"items": [RESERVATION], "total": 1}
        assert client.get("/api/v1/reservations?limit=1000").status_code == 422
        gone = client.delete("/api/v1/reservations/R-1")
        assert (gone.status_code, gone.content) == (204, b"")

        body = {"guest": "Ana", "nights": 3, "notes": None}
        assert client.post("/api/v1/reservations", json=body, headers=headers).status_code == 201
        wrong = client.post("/api/v1/reservations", json={"nights": 1, "status": "?"}, headers={"X-Hotel": "9"})
        assert len(wrong.json()["detail"]) == 4

        location = client.post("/api/v1/hotels/LIS 1/exports").headers["Location"]
        assert location.startswith("/api/v1/hotels/LIS%201/exports/") and "{" not in location
        assert [client.head(location).status_code for _ in range(2)] == [200, 201]
        assert client.get(location).json() == {"rows": 7}


def test_swagger_2():
    found, dps = _convert(
        """\
swagger: "2.0"
info: {title: Old API}
basePath: /v1
produces: [application/json;charset=UTF-8]
securityDefinitions: {oauth: {type: oauth2, flow: application, tokenUrl: "https://x.example/v1/token"}}
paths:
  /token:
    post: {operationId: token, responses: {200: {description: ok}}}
  /rates:
    post:
      operationId: pushRates
      parameters:
        - {name: body, in: body, schema: {type: object, required: [rate], properties: {rate: {type: number}}}}
        - {name: tags, in: query, required: true, type: array, items: {type: string}}
      responses: {200: {schema: {type: object}, examples: {application/json: {ok: true}}}}
  /xml:
    get: {produces: [application/xml], responses: {200: {schema: {type: object}}}}
""",
        validate=True,
    )
    assert dps["token"].pattern == "oauth" and dps["token"].endpoints[0].path == "/v1/token"
    assert found.payloads == {"push-rates": {"ok": True}}
    assert dps["push-rates"].endpoints[0].validate == {
        "query": {"tags": {"required": True}},
        "body": {"rate": {"required": True, "type": "number"}},
    }
    assert "application/xml" in found.notes[0]


@pytest.mark.parametrize(
    "schema, sample",
    [
        ({"type": "integer"}, 1),
        ({"type": "integer", "minimum": 5, "exclusiveMinimum": True}, 6),
        ({"type": "number", "maximum": 0.5}, 0.5),
        ({"type": "boolean"}, True),
        ({"type": "string", "format": "uuid"}, "3f2b8c1e-5d4a-4b6f-9c0d-1e2f3a4b5c6d"),
        ({"type": "string", "minLength": 8}, "stringxx"),
        ({"type": ["null", "integer"]}, 1),
        ({"const": "x"}, "x"),
        ({"examples": [None, 4]}, 4),
        ({"default": 0, "type": "integer"}, 0),
        ({"enum": [None, "b"]}, "b"),
        ({"items": {"type": "integer"}}, [1]),
        ({"type": "null"}, {}),
        ({}, {}),
        ({"allOf": [{"properties": {"a": {"type": "integer"}}}, {"properties": {"b": {"type": "boolean"}}}]},)
        + ({"a": 1, "b": True},),
        ({"oneOf": [{"type": "null"}, {"type": "integer"}]}, 1),
    ],
)
def test_samples_from_schemas(schema, sample):
    assert _one(_answers(schema))[1] == sample


def test_an_empty_example_is_no_example():
    assert _one(_answers({"properties": {"n": {"type": "integer"}}}, example={}))[1] == {"n": 1}
    assert _one(_answers({"type": "object"}, example=None))[1] == {}
    assert _one(_answers({}, examples={"a": {"value": {"n": 1}}}))[1] == {"n": 1}


def test_samples_end():
    """Schemas that contain themselves, and very large ones."""
    node = {"type": "object", "properties": {"next": {"$ref": "#/components/schemas/N"}, "n": {"type": "integer"}}}
    tree = {"type": "array", "items": {"$ref": "#/components/schemas/T"}}
    schemas = {"N": node, "T": {"type": "object", "properties": {"children": tree}}}
    root = {"components": {"schemas": schemas}}
    assert _one(_answers({"$ref": "#/components/schemas/N"}), **root)[1] == {"n": 1}
    assert _one(_answers({"$ref": "#/components/schemas/T"}), **root)[1] == {"children": []}
    wide = {"type": "object", "properties": {f"f{i}": {"type": "integer"} for i in range(5000)}}
    assert 1000 < len(_one(_answers(wide))[1]) <= 2000


@pytest.mark.parametrize(
    "query, fields, expected",
    [
        (["cursor", "limit"], {"nextCursor": "string"}, {"style": "cursor", "cursor_field": "nextCursor"}),
        (["page", "perPage"], {"hasMore": "boolean"}, {"style": "page_number", "size_param": "perPage"}),
        (["page"], {}, None),
        (["offset", "limit"], {"hotel": "object"}, None),  # the envelope would lose it
        (["offset", "limit"], {"others": "array"}, None),
    ],
)
def test_pagination_styles(query, fields, expected):
    properties = {"data": {"type": "array", "items": {"type": "object"}}}
    properties |= {name: {"type": kind} for name, kind in fields.items()}
    operation = _answers({"type": "object", "properties": properties})
    operation["parameters"] = [{"name": q, "in": "query", "schema": {"type": "string"}} for q in query]
    dp, _ = _one(operation)
    assert dp.pattern == ("fetch" if expected is None else "paginated")
    assert expected is None or expected.items() <= dp.pagination.items()


def test_a_job_with_its_id_in_the_body_and_one_with_no_result():
    done = _answers({}, example={"ok": True})
    submit = {"responses": {"202": {"content": {"application/json": {"example": {"jobId": "7"}}}}}}
    doc = {"openapi": "3.0.0", "paths": {"/jobs": {"post": submit}, "/jobs/{jobId}": {"get": done}}}
    submit_step = parse_partner_yaml(convert(doc, "p").yaml_text).datapoints[0].endpoints[0]
    assert submit_step.response == {"status": 202, "generates_id": True, "id_body_field": "jobId"}
    del doc["paths"]["/jobs/{jobId}"]
    found = convert(doc, "p")
    assert "no GET for its result" in found.notes[0] and found.payloads == {"post-jobs": {"jobId": "7"}}


def _jobs(paths):
    """Import *paths* (``"POST /a": response of the 202`` or ``"GET /b"``) → ``{datapoint: [method and path]}``."""
    doc = {"openapi": "3.0.0", "paths": {}}
    for route, accepted in paths.items():
        method, path = route.split()
        done = {"200": {"content": {"application/json": {"example": {"done": True}}}}}
        responses = done if accepted is None else accepted if "201" in accepted else {"202": accepted}
        operation = {"operationId": f"{method} {path}", "responses": responses}
        doc["paths"].setdefault(path, {})[method.lower()] = operation
    found = convert(doc, "p")
    dps = parse_partner_yaml(found.yaml_text, strict=True).datapoints
    return found, [[f"{ep.method} {ep.path}" for ep in dp.endpoints] for dp in dps if dp.pattern == "polling"]


LOCATION = {"headers": {"location": {"schema": {"type": "string"}}}}


@pytest.mark.parametrize(
    "start, answer, result",
    [
        ("POST /h/{h}/notesMassUpdate", {}, "/h/{h}/massUpdate"),  # the end of the name
        ("POST /h/{h}/blocks/{b}/rooming-list", {}, "/h/{h}/rooming-list"),  # the same name, further up
        ("DELETE /h/stays", {}, "/h/stays"),
        ("POST /exports", LOCATION, "/jobs"),  # one place for every job
        ("POST /start", {"links": {"r": {"operationId": "GET /results/{x}"}}}, "/results"),
    ],
)
def test_a_job_with_its_result_on_another_path(start, answer, result):
    _, jobs = _jobs({start: answer, f"GET {result}/{{x}}": None})
    assert jobs == [[start, f"GET {result}/{{id}}"]]


@pytest.mark.parametrize(
    "paths",
    [
        {"POST /runs/{r}/cancel": {}, "GET /jobs/{x}": None},  # a job, but nothing says it is this one
        {"POST /exports": LOCATION, "GET /jobs/{x}": None, "GET /tasks/{x}": None},  # which one?
        {"POST /oldorders": {}, "GET /orders/{x}": None},  # not a word of its own
        {"POST /bigOrders": {}, "GET /orders/{x}": None, "POST /orders": {"201": {}}},  # orders, not jobs
        {"POST /h/{h}/orders": {}, "GET /g/{g}/orders/{x}": None},
        {"PUT /orders/{x}": {}, "GET /orders/{x}": None},
    ],
)
def test_a_result_that_may_not_be_of_the_job_is_left_alone(paths):
    assert _jobs(paths)[1] == []


def test_several_jobs_share_one_result(tmp_path):
    starts = ["POST /hotels/{id}/notesMassUpdate", "POST /hotels/{id}/tracesMassUpdate"]
    found, jobs = _jobs({starts[0]: {}, starts[1]: {}, "GET /hotels/{id}/massUpdate/{x}": None})
    assert jobs == [[*(s.replace("{id}", "{parent_id}") for s in starts), "GET /hotels/{parent_id}/massUpdate/{id}"]]
    assert found.notes == [
        "GET /hotels/{id}/massUpdate/{x}: taken for the result of /hotels/{id}/notesMassUpdate, "
        "/hotels/{id}/tracesMassUpdate. Check it"
    ]
    (tmp_path / "partners" / "p" / "payloads").mkdir(parents=True)
    (tmp_path / "partners" / "p" / "partner.yaml").write_text(found.yaml_text)
    for name, payload in found.payloads.items():
        (tmp_path / "partners" / "p" / "payloads" / f"{name}.json").write_text(json.dumps(payload))
    with TestClient(create_app(partners_dir=tmp_path / "partners", db_path=tmp_path / "t.db")) as client:
        locations = [
            client.post(f"/hotels/LIS/{name}").headers["Location"] for name in ("notesMassUpdate", "tracesMassUpdate")
        ]
        assert len(set(locations)) == 2 and all(loc.startswith("/hotels/LIS/massUpdate/") for loc in locations)
        assert [client.get(loc).json() for loc in locations] == [{"done": True}] * 2


def test_token_endpoint_by_its_answer():
    token = _answers({"properties": {"access_token": {"type": "string"}, "expires_in": {"type": "integer"}}})
    assert _one(token, "/login", "post")[0].pattern == "oauth"
    token = _answers({"properties": {"access_token": {"type": "string"}, "hotels": {"type": "array"}}})
    assert _one(token, "/login", "post")[0].pattern == "fetch"  # not a standard one


def test_paths_imnot_cannot_take():
    ok = _answers({"type": "object"})
    paths = {"/healthz": {"get": ok}, "/a/{id}": {"get": ok}, "/a/{code}": {"get": ok}}
    paths |= {"/b/{1st}/{x-y}/{x_y}?q={q}": {"get": ok}}
    found = convert({"openapi": "3.0.0", "paths": paths}, "p")
    dps = parse_partner_yaml(found.yaml_text, strict=True).datapoints
    assert [ep.path for dp in dps for ep in dp.endpoints] == ["/a/{id}", "/b/{p_1st}/{x_y}/{x_y_}"]
    assert len(found.notes) == 2


def test_ids_dates_and_references_into_lists():
    text = """\
openapi: 3.0.0
paths:
  /days/{day}:
    get:
      parameters: [{name: day, in: path, schema: {type: string, format: date}}]
      responses:
        default: {content: {application/json: {example: {from: 2027-01-01}}}}
  /rates/{code}:
    get:
      parameters: [{name: code, in: path, example: a/b, schema: {type: string}}]
      responses: {2XX: {content: {application/json: {schema: {$ref: "#/x-schemas/0"}}}}}
x-webhooks: {empty: {description: no operation}}
x-schemas: [{type: object, properties: {deep: {type: file}}}]
"""
    assert convert(parse_document(text), "p").payloads == {
        "get-days-day": {"2027-01-31": {"from": "2027-01-01"}},
        "get-rates-code": {"1": {"deep": None}},
    }


def test_operations_with_the_same_name():
    ok = {**_answers({"type": "object"}), "operationId": "get"}
    found = convert({"openapi": "3.0.0", "paths": {"/a": {"get": ok}, "/b": {"get": ok}}}, "p")
    assert set(found.payloads) == {"get", "get-2"}


@pytest.mark.parametrize("pattern", ["/reservations/{reservation-id}", "getRes*", "Reservations", "/api/v1/*/{*"])
def test_only_picks_operations(pattern):
    found, dps = _convert(only=[pattern])
    assert "get-reservation" in dps and "oauth-token" not in dps and "reservation-created" not in dps


def test_only_picks_webhooks_and_base_path_can_change():
    assert set(_convert(only=["reservationCreated"])[1]) == {"reservation-created"}
    dps = _convert(only=["listReservations"], base_path="harbour/")[1]
    assert dps["list-reservations"].endpoints[0].path == "/harbour/reservations"
    assert (
        _convert(only=["listReservations"], base_path="")[1]["list-reservations"].endpoints[0].path == "/reservations"
    )


@pytest.mark.parametrize(
    "text, message",
    [
        ("{", "not valid JSON or YAML"),
        ("- 1", "not an OpenAPI document"),
        ("a: 1", "expected 'openapi: 3.x'"),
        ("a: &a [*a]", "nested too deeply"),
        (
            "\n".join(["a0: &a0 [1]"] + [f"a{i}: &a{i} [{', '.join([f'*a{i - 1}'] * 9)}]" for i in range(1, 30)]),
            "too large",
        ),
        ("openapi: 3.0.0", "no operation imnot can mock"),
        ("{openapi: 3.0.0, paths: {/a: {get: {$ref: '#/nope'}}}}", "points to nothing"),
        ("{openapi: 3.0.0, paths: {/a: {$ref: '#/paths/~1a'}}}", "points to itself"),
        ("{openapi: 3.0.0, paths: {/a: {get: {$ref: 'other.yaml#/a'}}}}", "in another document"),
    ],
)
def test_bad_documents(text, message):
    with pytest.raises(OpenAPIError, match=message):
        convert(parse_document(text), "p")
    if "in another" not in message:
        return
    with pytest.raises(OpenAPIError, match="no operation matches zz"):
        convert(parse_document(SPEC), "p", only=["zz"])


def test_a_document_that_never_ends():
    schema = {}
    schema["allOf"] = [{"properties": {"a": schema}}]
    with pytest.raises(OpenAPIError, match="nested too deeply"):
        convert({"openapi": "3.0.0", "paths": {"/a": {"get": _answers(schema)}}}, "p")


def test_references_to_files_next_to_the_document(tmp_path):
    (tmp_path / "schemas").mkdir()
    (tmp_path / "schemas" / "rate.yaml").write_text("Rate: {properties: {day: {$ref: '#/Day'}}}\nDay: {enum: [mon]}")
    main = tmp_path / "spec.json"
    spec = {"openapi": "3.0.0", "paths": {"/a": {"get": _answers({"$ref": "schemas/rate.yaml#/Rate"})}}}
    main.write_text(json.dumps(spec))
    assert convert(spec, "p", source=main).payloads == {"get-a": {"day": "mon"}}
    (tmp_path / "schemas" / "rate.yaml").unlink()
    with pytest.raises(OpenAPIError, match="cannot read the file"):
        convert(spec, "p", source=main)


def test_validation_rules_leave_out_what_imnot_cannot_check():
    parameters = [
        {"name": "day", "in": "query", "schema": {"type": "string", "pattern": "^(?<js>x)$"}},
        {"name": "ids", "in": "query", "schema": {"type": "array"}},
        {"name": "trace", "in": "header", "schema": {"type": "string"}},
        {
            "name": "n",
            "in": "query",
            "schema": {"type": "integer", "minimum": 1, "maximum": 9, "exclusiveMaximum": True},
        },
    ]
    doc = {"openapi": "3.0.0", "paths": {"/a": {"get": {**_answers({}), "parameters": parameters}}}}
    found = convert(doc, "p", validate=True)
    endpoint = parse_partner_yaml(found.yaml_text, strict=True).datapoints[0].endpoints[0]
    assert endpoint.validate == {"query": {"n": {"type": "integer", "min": 1}}}


# ---------------------------------------------------------------------------
# The command
# ---------------------------------------------------------------------------


def test_command_does_not_overwrite_without_force(imported):
    folder, _ = imported
    payload = folder / "partners" / "harbour-pms" / "payloads" / "get-reservations-search.json"
    payload.write_text("{}")
    again = CliRunner().invoke(cli, ["import", "openapi", "spec.yaml"])
    assert again.exit_code == 2 and "--force" in again.output and payload.read_text() == "{}"
    assert CliRunner().invoke(cli, ["import", "openapi", "spec.yaml", "--force"]).exit_code == 0
    assert json.loads(payload.read_text()) == {"found": 3}


def test_command_dry_run_prints_the_yaml(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "s.yaml").write_text(SPEC)
    result = CliRunner().invoke(cli, ["import", "openapi", "s.yaml", "--dry-run", "--partner", "h"])
    assert yaml.safe_load(result.stdout)["partner"] == "h" and "note:" in result.stderr
    assert not (tmp_path / "partners").exists()


def test_command_reads_urls_and_reports_errors(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    def get(url, **kwargs):
        status = 200 if url.endswith("ok") else 404
        return httpx.Response(status, text=SPEC, request=httpx.Request("GET", url))

    monkeypatch.setattr(cli_module.httpx, "get", get)
    run = CliRunner().invoke
    assert run(cli, ["import", "openapi", "https://x.example/ok"]).exit_code == 0
    for bad in ("https://x.example/missing", "missing.yaml"):
        result = run(cli, ["import", "openapi", bad])
        assert result.exit_code == 1 and bad in result.output
    assert run(cli, ["import", "openapi", "https://x.example/ok", "--partner", "../x"]).exit_code == 1


def test_a_no_content_answer_has_no_body_over_real_http(tmp_path):
    """uvicorn raises when a 204 carries a body; TestClient does not notice."""
    import socket
    import threading
    import time

    import uvicorn

    ok = {"responses": {"204": {"description": "gone"}}}
    found = convert({"openapi": "3.0.0", "paths": {"/a": {"delete": ok}}}, "p")
    (tmp_path / "partners" / "p").mkdir(parents=True)
    (tmp_path / "partners" / "p" / "partner.yaml").write_text(found.yaml_text)
    errors = []
    app = create_app(partners_dir=tmp_path / "partners", db_path=tmp_path / "t.db")

    async def watched(scope, receive, send):
        try:
            await app(scope, receive, send)
        except Exception as exc:
            errors.append(exc)
            raise

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        server = uvicorn.Server(uvicorn.Config(watched, log_level="critical"))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        deadline = time.monotonic() + 10
        while not server.started and time.monotonic() < deadline:
            time.sleep(0.02)
        answer = httpx.delete(f"http://127.0.0.1:{sock.getsockname()[1]}/a", trust_env=False)
        server.should_exit = True
        thread.join(10)
    assert answer.status_code == 204 and errors == []


def test_force_removes_the_payloads_of_the_earlier_import(imported):
    folder, _ = imported
    run = CliRunner().invoke
    assert run(cli, ["import", "openapi", "spec.yaml", "--only", "getReservation", "--force"]).exit_code == 0
    assert [p.name for p in folder.glob("partners/*/payloads/*")] == ["get-reservation.json"]
    assert run(cli, ["validate"]).exit_code == 0


# ---------------------------------------------------------------------------
# POST /imnot/admin/partners/import/openapi
# ---------------------------------------------------------------------------

IMPORT = "/imnot/admin/partners/import/openapi"


@pytest.mark.parametrize("stateless", [False, True])
def test_endpoint_imports_and_answers_at_once(tmp_path, stateless):
    partners = tmp_path / "partners"
    partners.mkdir()
    app = create_app(partners_dir=partners, db_path=tmp_path / "t.db", stateless=stateless)
    with TestClient(app) as client:
        first = client.post(IMPORT, content=SPEC, params={"only": ["getReservation", "listReservations"]})
        assert first.status_code == 201, first.text
        assert first.json()["partner"] == "harbour-pms" and first.json()["persisted"] is not stateless
        assert [dp["pattern"] for dp in first.json()["datapoints"]] == ["paginated", "fetch"]
        assert client.get("/api/v1/reservations/R-1").json() == RESERVATION

        again = client.post(IMPORT, content=SPEC)
        assert again.status_code == 409 and again.json()["partner"] == "harbour-pms"

        replaced = client.post(IMPORT, content=SPEC, params={"only": "getRes*", "validate": "true", "force": "true"})
        assert replaced.status_code == 200 and replaced.json()["created"] is False
        assert client.get("/api/v1/reservations").status_code == 404
        assert client.get("/api/v1/reservations/R-1").json() == RESERVATION
        client.post("/imnot/admin/reload")
        assert client.get("/api/v1/reservations/R-1").status_code == (404 if stateless else 200)
    files = sorted(p.name for p in partners.rglob("*") if p.is_file())
    assert files == ([] if stateless else ["get-reservation.json", "partner.yaml"])


def test_endpoint_errors(tmp_path):
    (tmp_path / "partners").mkdir()
    secret = tmp_path / "secret.yaml"
    secret.write_text("{a: 1}")
    with TestClient(create_app(partners_dir=tmp_path / "partners", db_path=tmp_path / "t.db")) as client:
        reads_a_file = f"{{openapi: 3.0.0, paths: {{/a: {{$ref: '{secret}'}}}}}}"
        for body in ("nope", b"\xff\xfe", reads_a_file):
            assert client.post(IMPORT, content=body).status_code == 422
        assert client.post(IMPORT, content=SPEC, params={"partner": "../x"}).status_code == 422
        assert "in another document" in client.post(IMPORT, content=reads_a_file).json()["detail"]
    assert list((tmp_path / "partners").iterdir()) == []
    with TestClient(create_app(partners_dir=None, db_path=tmp_path / "t.db")) as client:
        assert client.post(IMPORT, content=SPEC).status_code == 400


def test_endpoint_when_the_partners_directory_cannot_be_written(tmp_path, monkeypatch):
    def denied(*args, **kwargs):
        raise PermissionError(13, "Permission denied")

    (tmp_path / "partners").mkdir()
    monkeypatch.setattr("imnot.engine.router.register_partner", denied)
    with TestClient(create_app(partners_dir=tmp_path / "partners", db_path=tmp_path / "t.db")) as client:
        assert client.post(IMPORT, content=SPEC).status_code == 403
