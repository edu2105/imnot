"""
Request and response bodies that are not JSON.

A payload or a ``body:`` that is text starting with ``<`` is XML: it is sent as written, as
``application/xml`` (or the ``Content-Type`` of ``headers:``) and in the encoding it declares. Any other text
is sent as it is only when ``headers:`` gives a ``Content-Type`` that is not JSON (``text/csv``); without one it
is a JSON string, as always.

An XML request is read into the shape people know from ``xmltodict``, so ``validate:``, ``{{body.x}}`` and
``rate_limit.by`` work on it: ``{"Root": {"@attribute": "x", "Child": "text", "Repeated": [{…}, {…}]}}``.
Namespace prefixes are dropped (``soap:Body`` is ``Body``).
"""

from __future__ import annotations

import html
import json
import re
from collections.abc import Mapping
from typing import Any
from xml.parsers import expat  # nosec B407 — documents with a DTD, where the attacks live, are refused below

from fastapi import Request
from fastapi.responses import JSONResponse, Response

XML_TYPE = "application/xml"
_DECLARED_ENCODING = re.compile(r"""^<\?xml[^>]*?\sencoding\s*=\s*["']([A-Za-z0-9._-]+)["']""")
_CHARSET = re.compile(r"""charset\s*=\s*["']?([A-Za-z0-9._-]+)""", re.I)


def is_xml(value: Any) -> bool:
    """True for text that starts with ``<``. No JSON document does."""
    return isinstance(value, str) and value.lstrip().startswith("<")


def xml_escape(value: Any) -> str:
    """*value* as text for an XML element or attribute."""
    if value is None:
        return ""
    return html.escape(value if isinstance(value, str) else json.dumps(value))


# ---------------------------------------------------------------------------
# Sending
# ---------------------------------------------------------------------------


def text_body(content: Any, headers: Mapping[str, str]) -> tuple[bytes, str] | None:
    """``(bytes, content type)`` when *content* goes out as text, or None when it goes out as JSON."""
    if not isinstance(content, str):
        return None
    content_type = next((v for k, v in headers.items() if k.lower() == "content-type"), None)
    if content_type is None and not is_xml(content):
        return None
    kind = (content_type or XML_TYPE).split(";")[0].strip().lower()
    if kind.endswith(("/json", "+json")):
        return None
    encoding = _encoding(content, content_type)
    # A character the encoding lacks goes as &#8364; in XML, and as "?" in other text.
    return content.encode(encoding, "xmlcharrefreplace" if is_xml(content) else "replace"), content_type or XML_TYPE


def body_response(status: int, content: Any, headers: Mapping[str, Any] | None = None) -> Response:
    """The response for a payload or a ``body:`` written by the user."""
    named = {str(k): str(v) for k, v in (headers or {}).items()}
    text = text_body(content, named)
    if text is None:
        return JSONResponse(status_code=status, content=content, headers=named)
    others = {k: v for k, v in named.items() if k.lower() != "content-type"}
    return Response(status_code=status, content=text[0], headers={**others, "Content-Type": text[1]})


# ---------------------------------------------------------------------------
# Reading
# ---------------------------------------------------------------------------


def parse_payload(raw: bytes, content_type: str | None = None) -> Any:
    """An uploaded payload or a payload file: JSON, or XML as text. Raises ValueError if it is neither."""
    try:
        return json.loads(raw)
    except RecursionError:
        raise ValueError("nested too deep") from None
    except ValueError:
        text = _decode(raw, content_type)
        if not is_xml(text):
            raise
        return text


async def read_body(request: Request) -> Any:
    """The request body as data, from JSON or XML; None when it is neither."""
    try:
        body = parse_payload(await request.body(), request.headers.get("content-type"))
        return _parse_xml(body) if is_xml(body) else body
    except ValueError:
        return None


def _encoding(text: str, content_type: str | None) -> str:
    """The charset of *content_type*, else the one the XML declares, else UTF-8 (also for an unknown name)."""
    found = _CHARSET.search(content_type or "") or _DECLARED_ENCODING.match(text.lstrip()[:200])
    if found:
        try:
            "".encode(found.group(1))
            return found.group(1)
        except (LookupError, UnicodeError):  # unknown, or not one for text
            pass
    return "utf-8"


def _decode(raw: bytes, content_type: str | None = None) -> str:
    """Raises ValueError (UnicodeDecodeError) for bytes that are not text in their encoding."""
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16")
    raw = raw.removeprefix(b"\xef\xbb\xbf")
    return raw.decode(_encoding(raw[:200].decode("latin-1"), content_type))


def _parse_xml(text: str) -> dict[str, Any]:
    root: dict[str, Any] = {}
    open_elements: list[tuple[str, dict[str, Any], list[str]]] = [("", root, [])]

    def local(name: str) -> str:
        return name.rpartition(":")[2]

    def start(name: str, attributes: dict[str, str]) -> None:
        named = {f"@{local(k)}": v for k, v in attributes.items() if k != "xmlns" and not k.startswith("xmlns:")}
        open_elements.append((local(name), named, []))

    def end(_: str) -> None:
        name, content, texts = open_elements.pop()
        text = "".join(texts).strip()
        value: Any = content or text
        if content and text:
            content["#text"] = text
        parent = open_elements[-1][1]
        if name not in parent:
            parent[name] = value
        elif isinstance(parent[name], list):
            parent[name].append(value)
        else:
            parent[name] = [parent[name], value]

    def refuse(*_: Any) -> None:
        raise ValueError("XML with a DTD is not read")

    parser = expat.ParserCreate()
    parser.buffer_text = True
    parser.StartElementHandler = start
    parser.EndElementHandler = end
    parser.CharacterDataHandler = lambda data: open_elements[-1][2].append(data)
    parser.StartDoctypeDeclHandler = refuse
    try:
        parser.Parse(text.strip(), True)
    except expat.ExpatError as exc:
        raise ValueError(f"invalid XML: {exc}") from None
    return root
