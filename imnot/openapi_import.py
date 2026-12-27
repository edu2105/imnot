"""
Turns an OpenAPI 3.x or Swagger 2.0 document into a partner: ``partner.yaml`` plus ``payloads/*.json``.

What each operation becomes:

- the OAuth token URL → ``oauth``
- an operation answering 202 and the ``GET`` with its result → one ``polling`` datapoint. The ``GET`` is on the same
  path plus an id, in the 202's ``links``, or under a name that matches; several jobs can share one
- a list with pagination parameters imnot knows → ``paginated``
- ``webhooks`` (or ``x-webhooks``, in 3.0) and operation ``callbacks`` → ``callback`` datapoints with no submit
- anything else with a JSON answer → ``fetch`` (by id when the path ends in one), so a test can change the answer
- an answer with no body → ``static``

Payloads are the document's examples or, without them, values made from the schema. They are the same on every
import. ``convert`` does no I/O except reading files that the document references next to it.
"""

from __future__ import annotations

import fnmatch
import json
import math
import re
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit

import yaml

from imnot.loader.yaml_loader import is_reserved_path

_METHODS = ("get", "post", "put", "patch", "delete", "head", "options")
_MAX_SAMPLE_VALUES = 2000  # values in one generated payload; deeper or later optional fields are left out
_MAX_SAMPLE_DEPTH = 12
_MAX_DOCUMENT_VALUES = 10_000_000  # the largest public documents have a few hundred thousand
_PARAM = re.compile(r"\{([^{}]*)\}")
_FORMATS = {
    "date": "2027-01-31",
    "date-time": "2027-01-31T10:00:00Z",
    "time": "10:00:00",
    "uuid": "3f2b8c1e-5d4a-4b6f-9c0d-1e2f3a4b5c6d",
    "email": "guest@example.com",
    "uri": "https://example.com",
    "url": "https://example.com",
    "hostname": "example.com",
    "ipv4": "192.0.2.1",
    "ipv6": "2001:db8::1",
    "byte": "aW1ub3Q=",
}
_PAGE_PARAMS = ("page", "pageNumber", "pageNum", "page_number", "pageIndex")
_SIZE_PARAMS = ("size", "pageSize", "page_size", "perPage", "per_page", "limit")
_TOTAL_FIELDS = ("total", "totalCount", "total_count", "totalResults", "totalItems", "count")
_MORE_FIELDS = ("hasMore", "has_more", "hasNext", "has_next")
_CURSOR_FIELDS = ("nextCursor", "next_cursor", "cursor")
_TOKEN_FIELDS = {"access_token", "token_type", "expires_in", "scope", "refresh_token"}
_JOB_RESOURCES = {"job", "jobs", "operation", "operations", "task", "tasks"}  # one status route for every job
_RULE_TYPES = {"string", "integer", "number", "boolean", "array", "object"}


class OpenAPIError(ValueError):
    """The document cannot be imported; the message says why."""


@dataclass
class Imported:
    partner: str
    yaml_text: str
    payloads: dict[str, Any]  # by datapoint
    notes: list[str]  # what was left out or needs a look


@dataclass
class _Operation:
    method: str
    path: str  # with the base path, and parameter names imnot accepts
    raw: dict[str, Any]
    parameters: list[dict[str, Any]]
    name: str
    status: int
    schema: Any  # of the answer; None when it has no JSON body
    example: Any  # the document's own example, or _NONE
    content_types: list[str]

    @property
    def last_param(self) -> str | None:
        match = _PARAM.fullmatch(self.path.rsplit("/", 1)[-1])
        return match.group(1) if match else None


_NONE = object()


# ---------------------------------------------------------------------------
# Reading the document
# ---------------------------------------------------------------------------


def parse_document(text: str) -> dict[str, Any]:
    """The document as a dict, from JSON or YAML text."""
    try:
        doc = json.loads(text)
    except ValueError:
        try:
            doc = yaml.load(text, Loader=getattr(yaml, "CSafeLoader", yaml.SafeLoader))  # nosec B506 — safe loaders
        except yaml.YAMLError as exc:
            raise OpenAPIError(f"not valid JSON or YAML: {exc}") from None
    if not isinstance(doc, dict):
        raise OpenAPIError("not an OpenAPI document")
    try:
        if _size(doc, {}) > _MAX_DOCUMENT_VALUES:
            raise OpenAPIError("the document is too large")
    except RecursionError:
        raise OpenAPIError("the document is nested too deeply") from None
    return doc


def _size(node: Any, known: dict[int, int]) -> int:
    """How many values *node* has once written out. A few lines of YAML aliases can stand for billions."""
    if not isinstance(node, (dict, list)):
        return 1
    if id(node) not in known:
        known[id(node)] = 1 + sum(_size(v, known) for v in (node.values() if isinstance(node, dict) else node))
    return known[id(node)]


def _normalized(node: Any, base: str) -> Any:
    """String keys, dates as text (YAML reads both otherwise), and every ``$ref`` with the file it belongs to."""
    if isinstance(node, dict):
        out = {str(k): _normalized(v, base) for k, v in node.items()}
        ref = out.get("$ref")
        if isinstance(ref, str) and ref.startswith("#"):
            out["$ref"] = base + ref
        elif isinstance(ref, str) and base and not urlsplit(ref).scheme:
            file, _, pointer = ref.partition("#")
            out["$ref"] = f"{Path(base).parent / unquote(file)}#{pointer}"
        return out
    if isinstance(node, list):
        return [_normalized(v, base) for v in node]
    if isinstance(node, (date, datetime)):
        return node.isoformat()
    return node


class _Document:
    def __init__(self, doc: dict[str, Any], source: Path | None) -> None:
        self._main = str(source.resolve()) if source else ""
        self.root = _normalized(doc, self._main)
        self._files: dict[str, Any] = {self._main: self.root}

    def resolve(self, node: Any) -> Any:
        """*node*, following its ``$ref`` (and the ref of the ref)."""
        seen = set()
        while isinstance(node, dict) and isinstance(node.get("$ref"), str):
            ref = node["$ref"]
            if ref in seen:
                raise OpenAPIError(f"$ref {ref!r} points to itself")
            seen.add(ref)
            file, _, pointer = ref.partition("#")
            target = self._file(file, ref)
            for part in pointer.split("/")[1:]:
                key = unquote(part).replace("~1", "/").replace("~0", "~")
                if isinstance(target, list) and key.isdigit() and int(key) < len(target):
                    target = target[int(key)]
                elif isinstance(target, dict) and key in target:
                    target = target[key]
                else:
                    raise OpenAPIError(f"$ref {ref!r} points to nothing")
            node = target
        return node

    def _file(self, file: str, ref: str) -> Any:
        if file not in self._files:
            if not self._main or urlsplit(file).scheme in ("http", "https"):
                raise OpenAPIError(f"$ref {ref!r} is in another document; download them together, or use a bundled one")
            try:
                self._files[file] = _normalized(parse_document(Path(file).read_text(encoding="utf-8")), file)
            except (OSError, UnicodeDecodeError) as exc:
                raise OpenAPIError(f"$ref {ref!r}: cannot read the file ({exc})") from None
        return self._files[file]

    def mapping(self, node: Any) -> dict[str, Any]:
        node = self.resolve(node)
        return node if isinstance(node, dict) else {}


# ---------------------------------------------------------------------------
# Samples
# ---------------------------------------------------------------------------


class _Sampler:
    """Example values for a schema."""

    def __init__(self, doc: _Document) -> None:
        self.doc = doc

    def sample(self, schema: Any) -> Any:
        self.left = _MAX_SAMPLE_VALUES
        return self._value(schema, "", ())

    def merged(self, schema: Any, depth: int = 0) -> dict[str, Any]:
        """*schema* with its refs followed, ``allOf`` joined and the first of ``oneOf`` / ``anyOf`` picked."""
        schema = self.doc.mapping(schema)
        if depth > _MAX_SAMPLE_DEPTH or not any(k in schema for k in ("allOf", "oneOf", "anyOf")):
            return schema
        parts = list(schema["allOf"]) if isinstance(schema.get("allOf"), list) else []
        for key in ("oneOf", "anyOf"):
            options = [self.doc.mapping(o) for o in schema.get(key) or []]
            parts += [o for o in options if o.get("type") != "null"][:1]
        out: dict[str, Any] = {}
        for part in [*(self.merged(p, depth + 1) for p in parts), schema]:
            for key, value in part.items():
                if key in ("properties", "required") and key in out:
                    value = {**out[key], **value} if key == "properties" else [*out[key], *value]
                if key not in ("allOf", "oneOf", "anyOf"):
                    out[key] = value
        return out

    def _value(self, schema: Any, name: str, parents: tuple[int, ...]) -> Any:
        self.left -= 1
        target = self.doc.resolve(schema)
        schema = self.merged(schema)
        for key in ("example", "default", "const"):
            if schema.get(key) is not None:
                return schema[key]
        for key in ("examples", "enum"):
            options = [v for v in schema[key] if v is not None] if isinstance(schema.get(key), list) else []
            if options:
                return options[0]
        kind = schema.get("type")
        if isinstance(kind, list):  # 3.1: ["string", "null"]
            kind = next((k for k in kind if k != "null"), None)
        if kind == "object" or (kind is None and "properties" in schema):
            return self._object(schema, (*parents, id(target)))
        if kind == "array" or (kind is None and "items" in schema):
            items = self.doc.resolve(schema.get("items") or {})
            if id(items) in parents or len(parents) >= _MAX_SAMPLE_DEPTH or self.left <= 0:
                return []
            return [self._value(items, name, parents)]
        if kind in ("integer", "number"):
            return self._number(schema, kind)
        if kind == "boolean":
            return True
        return self._text(schema, name) if kind == "string" else {} if kind is None else None

    def _object(self, schema: dict[str, Any], parents: tuple[int, ...]) -> dict[str, Any]:
        out = {}
        properties = schema.get("properties")
        for name, raw in (properties if isinstance(properties, dict) else {}).items():
            prop = self.doc.resolve(raw)
            if not isinstance(prop, dict) or prop.get("writeOnly") or id(prop) in parents:
                continue
            if self.left <= 0 or len(parents) >= _MAX_SAMPLE_DEPTH:
                break
            out[name] = self._value(prop, name, parents)
        return out

    @staticmethod
    def _number(schema: dict[str, Any], kind: str) -> int | float:
        low, high = schema.get("minimum"), schema.get("maximum")
        value: Any = 1 if kind == "integer" else 1.5
        if _is_number(low) and value <= low:
            value = low + 1 if schema.get("exclusiveMinimum") is True else low
        if _is_number(high) and value > high:
            value = high
        return math.ceil(value) if kind == "integer" else value

    @staticmethod
    def _text(schema: dict[str, Any], name: str) -> str:
        if schema.get("format") in _FORMATS:
            return _FORMATS[schema["format"]]
        text, low, high = name or "string", schema.get("minLength"), schema.get("maxLength")
        if isinstance(low, int) and len(text) < low <= 1000:
            text = text.ljust(low, "x")
        return text[:high] if isinstance(high, int) and high >= 0 else text


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


# ---------------------------------------------------------------------------
# Conversion
# ---------------------------------------------------------------------------


def convert(
    doc: dict[str, Any],
    partner: str | None = None,
    *,
    source: Path | None = None,
    base_path: str | None = None,
    only: list[str] | tuple[str, ...] = (),
    validate: bool = False,
) -> Imported:
    """Make a partner out of an OpenAPI document. Raises OpenAPIError.

    *base_path* replaces the one in the document. *only* keeps the operations whose path, operationId or tag
    matches one of the patterns (``*`` allowed). With *validate* the mock rejects requests the document forbids.
    """
    try:
        return _Converter(_Document(doc, source), partner, base_path, tuple(only), validate).run()
    except RecursionError:
        raise OpenAPIError("the document is nested too deeply") from None


class _Converter:
    def __init__(
        self, doc: _Document, partner: str | None, base_path: str | None, only: tuple[str, ...], validate: bool
    ) -> None:
        self.doc, self.only, self.validate = doc, only, validate
        self.sampler = _Sampler(doc)
        root = doc.root
        self.v2 = str(root.get("swagger", "")).startswith("2")
        if not self.v2 and not str(root.get("openapi", "")).startswith("3"):
            raise OpenAPIError("expected 'openapi: 3.x' or 'swagger: \"2.0\"' at the top of the document")
        self.info = doc.mapping(root.get("info"))
        self.partner = partner or _slug(str(self.info.get("title") or "")) or "partner"
        self.base = self._base_path() if base_path is None else base_path
        self.base = "/" + self.base.strip("/") if self.base.strip("/") else ""
        self.notes: list[str] = []
        self.payloads: dict[str, Any] = {}
        self.names: set[str] = set()

    def _base_path(self) -> str:
        if self.v2:
            return str(self.doc.root.get("basePath") or "")
        servers = self.doc.root.get("servers")
        server = self.doc.mapping(servers[0]) if isinstance(servers, list) and servers else {}
        url, variables = str(server.get("url") or ""), self.doc.mapping(server.get("variables"))
        url = _PARAM.sub(lambda m: str(self.doc.mapping(variables.get(m.group(1))).get("default", m.group(1))), url)
        return urlsplit(url).path

    def run(self) -> Imported:
        operations = self._operations()
        used: set[int] = set()
        datapoints: list[tuple[Any, dict[str, Any]]] = []  # (sort key, datapoint)
        for dp, path in self._token_datapoints(operations, used):
            datapoints.append((_route_key(path), dp))
        for submits, checks, result in self._jobs([op for op in operations if id(op) not in used]):
            used.update(id(op) for op in (*submits, *checks, result))
            datapoints.append((_route_key(result.path), self._polling(submits, checks, result)))
        for op in operations:
            if id(op) not in used:
                datapoints.append((_route_key(op.path), self._plain(op)))
        # imnot answers with the first route that matches: /reservations/search goes before /reservations/{id}
        result = [dp for _, dp in sorted(datapoints, key=lambda item: item[0])]
        result += self._webhooks()
        if not result:
            what = f"no operation matches {', '.join(self.only)}" if self.only else "it has no operation imnot can mock"
            raise OpenAPIError("; ".join([what, *self.notes[:5]]))
        if any("429" in self.doc.mapping(op.raw.get("responses")) for op in operations):
            self.notes.append(
                "the document mentions 429 answers, but not the limits: add them with 'rate_limits:' "
                "to test how your code behaves"
            )
        partner = {
            "partner": self.partner,
            "description": _line(self.info.get("title")) or self.partner,
            "datapoints": result,
        }
        version = _line(self.info.get("version"))
        header = f"# Imported from {_line(self.info.get('title')) or 'an OpenAPI document'} {version}".rstrip()
        text = yaml.dump(partner, Dumper=_Dumper, sort_keys=False, width=1000)
        return Imported(self.partner, f"{header}\n{text}", self.payloads, self.notes)

    # -- operations ---------------------------------------------------------

    def _operations(self) -> list[_Operation]:
        out: list[_Operation] = []
        routes: set[tuple[str, str]] = set()
        for raw_path, raw_item in self.doc.mapping(self.doc.root.get("paths")).items():
            item = self.doc.mapping(raw_item)
            path = _clean_path(self.base + "/" + raw_path.lstrip("/"))
            for method in _METHODS:
                raw = self.doc.mapping(item.get(method)) if method in item else None
                if raw is None or not self._wanted(raw_path, path, raw):
                    continue
                where, route = f"{method.upper()} {path}", (method, _PARAM.sub("{}", path))
                if is_reserved_path(path):
                    self.notes.append(f"{where}: left out, imnot uses that path itself")
                elif route in routes:
                    self.notes.append(f"{where}: left out, another operation has the same route")
                else:
                    routes.add(route)
                    op = self._operation(method, path, item, raw)
                    if op is not None:
                        out.append(op)
        return out

    def _wanted(self, raw_path: str, path: str, raw: dict[str, Any]) -> bool:
        tags = raw.get("tags") if isinstance(raw.get("tags"), list) else []
        candidates = [raw_path, path, str(raw.get("operationId", "")), *map(str, tags)]
        return not self.only or any(fnmatch.fnmatchcase(c, p) for c in candidates for p in self.only)

    def _operation(self, method: str, path: str, item: dict[str, Any], raw: dict[str, Any]) -> _Operation | None:
        parameters: dict[tuple[Any, Any], dict[str, Any]] = {}
        for param in [*(item.get("parameters") or []), *(raw.get("parameters") or [])]:
            param = self.doc.mapping(param)
            parameters[param.get("in"), param.get("name")] = param
        responses = self.doc.mapping(raw.get("responses"))
        code = _success(responses, prefer_last=method == "head")
        response = self.doc.mapping(responses.get(code))
        status = int(code) if code.isdigit() else 200
        schema, example, types = self._json_body(response, raw)
        where = f"{method.upper()} {path}"
        if types and schema is None and example is _NONE and method != "head":
            self.notes.append(f"{where}: left out, it answers {', '.join(types)} and imnot only answers JSON")
            return None
        if status in (204, 304) or method == "head":
            schema, example = None, _NONE
        name = self._name(str(raw.get("operationId") or "") or f"{method}-{path[len(self.base) :]}")
        return _Operation(method, path, raw, list(parameters.values()), name, status, schema, example, types)

    def _json_body(self, holder: dict[str, Any], operation: dict[str, Any]) -> tuple[Any, Any, list[str]]:
        """``(schema, example, content types)`` of a response or request body; the schema is None without JSON."""
        if "schema" in holder or self.v2:
            examples = self.doc.mapping(holder.get("examples"))
            example = next((v for k, v in examples.items() if _is_json(k)), _NONE)
            schema = holder.get("schema")
            if schema is None and example is _NONE:
                return None, _NONE, []
            produces = operation.get("produces") or self.doc.root.get("produces") or ["application/json"]
            if not any(_is_json(str(t)) for t in produces):
                return None, _NONE, [str(t) for t in produces]
            return schema if schema is not None else {}, example, []
        content = self.doc.mapping(holder.get("content"))
        for kind, media in content.items():
            if _is_json(kind):
                media = self.doc.mapping(media)
                example = media.get("example", _NONE)
                for named in self.doc.mapping(media.get("examples")).values():
                    if example is _NONE:
                        example = self.doc.mapping(named).get("value", _NONE)
                return media.get("schema") or {}, example, []
        return None, _NONE, list(content)

    def _name(self, text: str) -> str:
        base = _slug(text) or "endpoint"
        name, n = base, 2
        while name in self.names:
            name, n = f"{base[:60]}-{n}", n + 1
        self.names.add(name)
        return name

    # -- datapoints ---------------------------------------------------------

    def _datapoint(self, name: str, raw: dict[str, Any], pattern: str, **rest: Any) -> dict[str, Any]:
        summary = _line(raw.get("summary") or raw.get("description"))
        return {"name": name, **({"description": summary} if summary else {}), "pattern": pattern, **rest}

    def _endpoint(self, op: _Operation, response: dict[str, Any]) -> dict[str, Any]:
        rules = self._rules(op) if self.validate else {}
        extra = {"validate": rules} if rules else {}
        return {"method": op.method.upper(), "path": op.path, **extra, "response": response}

    def _payload(self, schema: Any, example: Any) -> Any:
        """The document's example, or one made from the schema. Never null: imnot takes that for no payload."""
        value = self.sampler.sample(schema or {}) if example is _NONE or example in (None, {}) else example
        return {} if value is None else value

    def _sample(self, op: _Operation) -> Any:
        return self._payload(op.schema, op.example)

    def _plain(self, op: _Operation) -> dict[str, Any]:
        if op.schema is None:
            return self._datapoint(op.name, op.raw, "static", endpoints=[self._endpoint(op, {"status": op.status})])
        sample = self._sample(op)
        pagination = self._pagination(op, sample) if op.method == "get" else None
        if pagination:
            self.payloads[op.name] = sample[pagination["items_field"]]
            endpoint = self._endpoint(op, {"status": op.status})
            return self._datapoint(op.name, op.raw, "paginated", endpoints=[endpoint], pagination=pagination)
        response: dict[str, Any] = {"status": op.status}
        if op.method == "get" and op.last_param:
            response["payload_by"] = op.last_param
            sample = {self._param_sample(op, op.last_param): sample}
        self.payloads[op.name] = sample
        return self._datapoint(op.name, op.raw, "fetch", endpoints=[self._endpoint(op, response)])

    def _param_sample(self, op: _Operation, name: str) -> str:
        for param in op.parameters:
            if param.get("in") == "path" and _identifier(str(param.get("name"))) == name:
                schema = {**self.doc.mapping(param.get("schema") or param)}
                example = param.get("example")
                if example is not None and "/" not in str(example):  # one path segment
                    return str(example)
                if schema.get("type") == "string" and not {"example", "enum", "default", "format"} & set(schema):
                    break
                return str(self.sampler.sample(schema))
        return "1"

    def _pagination(self, op: _Operation, sample: Any) -> dict[str, Any] | None:
        if not isinstance(sample, dict):
            return None
        lists = [k for k, v in sample.items() if isinstance(v, list) and (not v or isinstance(v[0], dict))]
        if len(lists) != 1:
            return None
        query = {str(p.get("name")) for p in op.parameters if p.get("in") == "query"}
        found = {"items_field": lists[0]}
        cursor_field = next((f for f in _CURSOR_FIELDS if f in sample), None)
        page = next((p for p in _PAGE_PARAMS if p in query), None)
        size = next((p for p in _SIZE_PARAMS if p in query), None)
        if "cursor" in query and cursor_field:
            found = {"style": "cursor", **found, "cursor_field": cursor_field}
        elif {"offset", "limit"} <= query:
            found = {"style": "offset_limit", **found}
        elif page and size:
            found = {"style": "page_number", **found, "page_param": page, "size_param": size}
        else:
            return None
        for key, names in (("total_field", _TOTAL_FIELDS), ("has_more_field", _MORE_FIELDS)):
            field_name = next((f for f in names if f in sample), None)
            if field_name:
                found[key] = field_name
        lost = sorted(set(sample) - set(found.values()))
        if any(isinstance(sample[f], (dict, list)) for f in lost):
            return None  # more than counters around the list: imnot's envelope would lose data
        if lost:
            self.notes.append(f"{op.method.upper()} {op.path}: paginated answers do not include {', '.join(lost)}")
        return found

    def _token_datapoints(self, operations: list[_Operation], used: set[int]) -> list[tuple[dict[str, Any], str]]:
        root = self.doc.root
        schemes = root.get("securityDefinitions") if self.v2 else self.doc.mapping(root.get("components"))
        schemes = self.doc.mapping(schemes if self.v2 else schemes.get("securitySchemes"))
        paths = set()
        for scheme in schemes.values():
            scheme = self.doc.mapping(scheme)
            for flow in [scheme, *self.doc.mapping(scheme.get("flows")).values()]:
                url = self.doc.mapping(flow).get("tokenUrl")
                if isinstance(url, str) and urlsplit(url).path.strip("/"):
                    paths.add(_clean_path(urlsplit(url).path))
        out = []
        for op in operations:
            fields = set(self.sampler.merged(op.schema).get("properties") or {}) if op.schema is not None else set()
            standard = "access_token" in fields and fields <= _TOKEN_FIELDS
            if op.method == "post" and (standard or (op.path in paths and not fields)):
                used.add(id(op))
                paths.discard(op.path)
                out.append((self._oauth(op.name, op.path, op.raw), op.path))
        taken = {op.path for op in operations if op.method == "post"}
        for path in sorted(paths - taken):
            if not self.only and not is_reserved_path(path):
                out.append((self._oauth(self._name("oauth-token"), path, {"summary": "OAuth token"}), path))
        return out

    def _oauth(self, name: str, path: str, raw: dict[str, Any]) -> dict[str, Any]:
        response = {"status": 200}
        return self._datapoint(name, raw, "oauth", endpoints=[{"method": "POST", "path": path, "response": response}])

    def _jobs(self, operations: list[_Operation]) -> list[tuple[list[_Operation], list[_Operation], _Operation]]:
        """``(operations that start a job, status checks, result)`` for each result the 202 answers lead to."""
        results = [op for op in operations if op.method == "get" and op.last_param and op.schema is not None]
        groups: dict[int, tuple[list[_Operation], list[_Operation], _Operation]] = {}
        for submit in operations:
            if submit.status != 202 or submit.method in ("get", "head", "options"):
                continue
            result = self._job_result(submit, results, operations)
            if result is None:
                if submit.method == "post":
                    self.notes.append(
                        f"POST {submit.path}: answers 202, so it probably starts a job, but no GET for its result was "
                        "found. It answers a fixed response; see 'polling' in the docs"
                    )
                continue
            route = _PARAM.sub("{}", result.path)
            checks = [op for op in operations if op.method == "head" and _PARAM.sub("{}", op.path) == route]
            groups.setdefault(id(result), ([], checks, result))[0].append(submit)
        for submits, _, result in groups.values():
            guessed = [op.path for op in submits if _PARAM.sub("{}", op.path) != _PARAM.sub("{}", _parent(result.path))]
            if guessed:
                self.notes.append(f"GET {result.path}: taken for the result of {', '.join(guessed)}. Check it")
        return list(groups.values())

    def _job_result(
        self, submit: _Operation, results: list[_Operation], operations: list[_Operation]
    ) -> _Operation | None:
        """The ``GET`` that answers the result of the job *submit* starts, if the document lets us tell."""
        for link in self.doc.mapping(self._accepted(submit).get("links")).values():
            target = self.doc.mapping(link).get("operationId")
            linked = next((op for op in results if target and op.raw.get("operationId") == target), None)
            if linked and _params(_parent(linked.path)) <= _params(submit.path):
                return linked
        shape = _PARAM.sub("{}", submit.path)
        child = next((op for op in results if _PARAM.sub("{}", _parent(op.path)) == shape), None)
        if child or submit.last_param:
            return child

        # No path says it: /hotels/{h}/notesMassUpdate and /hotels/{h}/massUpdate/{id}, or /exports and /jobs/{id}
        name = _slug(submit.path.rsplit("/", 1)[-1])
        created = {op.path for op in operations if op.method == "post" and op.status != 202}
        same_name, shared = [], []
        for op in results:
            collection = _parent(op.path)
            folder, _, last = collection.rpartition("/")
            if collection in created or not f"{submit.path}/".startswith(f"{folder}/") or "{" in last:
                continue
            if f"-{name}".endswith(f"-{_slug(last)}"):
                same_name.append(op)
            elif last.lower() in _JOB_RESOURCES and self._location(submit):
                shared.append(op)
        if same_name:
            return max(same_name, key=lambda op: len(op.path))
        return shared[0] if len(shared) == 1 else None

    def _accepted(self, submit: _Operation) -> dict[str, Any]:
        return self.doc.mapping(self.doc.mapping(submit.raw.get("responses")).get("202"))

    def _location(self, submit: _Operation) -> str | None:
        """The ``Location`` header of the 202, as the document spells it."""
        headers = self.doc.mapping(self._accepted(submit).get("headers"))
        return next((h for h in headers if h.lower() == "location"), None)

    def _polling(self, submits: list[_Operation], checks: list[_Operation], result: _Operation) -> dict[str, Any]:
        def renamed(path: str) -> str:  # imnot's polling calls the job {id}, so nothing else can have that name
            return path.replace("{id}", "{parent_id}")

        endpoints = []
        for submit in submits:
            # The parameters before the id, by the names the operation that starts the job gives them.
            parent = _parent(result.path)
            if _PARAM.sub("{}", parent) == _PARAM.sub("{}", submit.path):
                parent = submit.path
            location = self._location(submit)
            body = self._sample(submit) if submit.schema is not None else None
            names = ("id", "jobid", "job_id", str(result.last_param).lower())
            id_field = next((f for f in body if f.lower() in names), None) if isinstance(body, dict) else None
            response: dict[str, Any] = {"status": 202, "generates_id": True}
            if id_field and not location:
                response["id_body_field"] = id_field
            else:
                response |= {"id_header": location or "Location", "id_header_value": f"{renamed(parent)}/{{id}}"}
            endpoints.append(self._endpoint(submit, response))
        for op in checks:
            answer: dict[str, Any] = {"status": op.status}
            if op.status != 200 and "200" in self.doc.mapping(op.raw.get("responses")):
                answer["pending"] = {"times": 1, "status": 200}
            endpoints.append(self._endpoint(op, answer))
        endpoints.append(self._endpoint(result, {"status": result.status, "returns_payload": True}))
        for endpoint in endpoints[: len(submits)]:
            endpoint["path"] = renamed(endpoint["path"])
        for endpoint in endpoints[len(submits) :]:
            endpoint["path"] = f"{renamed(_parent(result.path))}/{{id}}"
        main = submits[0] if len(submits) == 1 else result
        self.payloads[main.name] = self._sample(result)
        steps = [{"step": step, **endpoint} for step, endpoint in enumerate(endpoints, 1)]
        return self._datapoint(main.name, main.raw, "polling", endpoints=steps)

    def _webhooks(self) -> list[dict[str, Any]]:
        found = [
            (name, item)
            for name, item in self.doc.mapping(self.doc.root.get("webhooks") or self.doc.root.get("x-webhooks")).items()
            if self._wanted(name, name, self._first_operation(item)[1])
        ]
        for raw_path, item in self.doc.mapping(self.doc.root.get("paths")).items():
            for method, raw in self.doc.mapping(item).items():
                raw = self.doc.mapping(raw) if method in _METHODS else {}
                if raw.get("callbacks") and self._wanted(raw_path, _clean_path(f"{self.base}/{raw_path}"), raw):
                    for name, callback in self.doc.mapping(raw["callbacks"]).items():
                        found += [(name, target) for target in self.doc.mapping(callback).values()]
        out = []
        for name, item in found:
            method, raw = self._first_operation(item)
            if not method:
                continue
            schema, example, _ = self._json_body(self.doc.mapping(raw.get("requestBody")), raw)
            datapoint = self._name(name)
            self.payloads[datapoint] = self._payload(schema, example)
            webhook = {} if method == "post" else {"method": method.upper()}
            out.append(self._datapoint(datapoint, raw, "callback", webhook=webhook))
        if out:
            self.notes.append(
                f"{len(out)} webhook(s): the document does not say how they are signed. If they are, add 'signature:'"
            )
        return out

    def _first_operation(self, item: Any) -> tuple[str, dict[str, Any]]:
        item = self.doc.mapping(item)
        return next(((m, self.doc.mapping(item[m])) for m in _METHODS if m in item), ("", {}))

    # -- validation rules ---------------------------------------------------

    def _rules(self, op: _Operation) -> dict[str, Any]:
        rules: dict[str, dict[str, Any]] = {"query": {}, "headers": {}, "body": {}}
        body_schema = None
        for param in op.parameters:
            where, schema = param.get("in"), param.get("schema") or param
            if where == "body":
                body_schema = param.get("schema")
            elif where in ("query", "header"):
                rule = self._rule(schema, param.get("required") is True, text=True)
                if rule:
                    rules["query" if where == "query" else "headers"][str(param.get("name"))] = rule
        if op.raw.get("requestBody"):
            body_schema = self._json_body(self.doc.mapping(op.raw["requestBody"]), {})[0]
        if body_schema is not None:
            merged = self.sampler.merged(body_schema)
            required = merged.get("required") if isinstance(merged.get("required"), list) else []
            for name, schema in self.doc.mapping(merged.get("properties")).items():
                rule = self._rule(schema, name in required)
                if rule:
                    rules["body"][name] = rule
        return {section: fields for section, fields in rules.items() if fields}

    def _rule(self, schema: Any, required: bool, text: bool = False) -> dict[str, Any]:
        """*text*: the value travels as text (query, headers), where a list or an object has its own notation."""
        schema = self.sampler.merged(schema)
        rule: dict[str, Any] = {"required": True} if required else {}
        kind = schema.get("type")
        nullable = schema.get("nullable") or schema.get("x-nullable") or isinstance(kind, list)
        if nullable or (text and kind not in ("string", "integer", "number", "boolean")):
            return rule
        if kind in _RULE_TYPES and not (text and kind == "string"):  # a header is always text
            rule["type"] = kind
        if isinstance(schema.get("enum"), list) and schema["enum"]:
            rule["allowed"] = schema["enum"]
        if kind in ("integer", "number"):
            limits = (("min", "minimum", "exclusiveMinimum"), ("max", "maximum", "exclusiveMaximum"))
            for key, bound, exclusive in limits:
                if _is_number(schema.get(bound)) and schema.get(exclusive) is not True:
                    rule[key] = schema[bound]
        pattern = schema.get("pattern")
        if kind == "string" and isinstance(pattern, str):
            try:
                re.compile(pattern)
            except re.error:
                return rule  # JavaScript syntax Python does not have
            rule["pattern"] = pattern
        return rule


# ---------------------------------------------------------------------------
# Text
# ---------------------------------------------------------------------------


class _Dumper(yaml.SafeDumper):
    def ignore_aliases(self, data: Any) -> bool:
        return True  # the same rule twice is written twice, not as &id001 / *id001


def _slug(text: str) -> str:
    text = re.sub(r"([a-z0-9])([A-Z])", r"\1-\2", text)
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:64].strip("-")


def _line(text: Any) -> str:
    """The first line of *text*, without HTML and not too long."""
    lines = re.sub(r"<[^<>]*>", " ", str(text or "")).strip().splitlines()
    line = " ".join(lines[0].split()) if lines else ""
    return line if len(line) <= 120 else line[:117].rstrip() + "..."


def _identifier(name: str) -> str:
    name = re.sub(r"\W", "_", name, flags=re.ASCII) or "param"
    return f"p_{name}" if name[0].isdigit() else name


def _clean_path(path: str) -> str:
    """*path* with parameter names Python accepts, each one once, and no query string or fragment."""
    path = re.sub(r"/{2,}", "/", re.split(r"[?#]", path)[0])
    seen: set[str] = set()

    def rename(match: re.Match[str]) -> str:
        name = _identifier(match.group(1))
        while name in seen:
            name += "_"
        seen.add(name)
        return f"{{{name}}}"

    return _PARAM.sub(rename, path).rstrip("/") or "/"


def _parent(path: str) -> str:
    return path.rsplit("/", 1)[0]


def _params(path: str) -> set[str]:
    return set(_PARAM.findall(path))


def _route_key(path: str) -> list[tuple[bool, str]]:
    return [("{" in segment, segment) for segment in path.split("/")]


def _is_json(content_type: str) -> bool:
    kind = content_type.split(";")[0].strip().lower()
    return kind in ("application/json", "text/json", "*/*", "application/*") or kind.endswith("+json")


def _success(responses: dict[str, Any], prefer_last: bool) -> str:
    codes = sorted(c for c in responses if re.fullmatch(r"2\d\d", c))
    if codes:
        return codes[-1] if prefer_last and codes[-1] == "201" else codes[0]
    return next((c for c in responses if c.upper() == "2XX"), "default")
