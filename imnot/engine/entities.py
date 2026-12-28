"""
Entities: invented but consistent data (``entities:`` in partner.yaml).

An entity (a reservation, a rate, a guest) lists its ``values``, generated for each new one, and the
``payloads`` they go into, by datapoint, so the webhook, the detail and the list talk about the same thing::

    entities:
      reservation:
        values:
          id: "R-{{digits(8)}}"
          nights: "{{int(1, 7)}}"
          check_in: "{{today(+10d)}}"
          check_out: "{{date(check_in, nights)}}"
        payloads:
          reservation-created: {reservationId: "{{id}}"}
        variants:
          long: {nights: 30}

- A value can use the ones above it, by name, and the ``GENERATORS``. A payload uses the values.
- A string that is exactly one placeholder keeps the type (``"{{nights}}"`` → ``3``), like in ``templating.py``,
  whose own placeholders (``{{request_id}}``, ``{{body.x}}``…) are left for when the payload is sent.
- Each value draws from its own random source, made from the seed and its name: the same seed gives the same
  entity, and overriding one value changes only it and those that depend on it.

``parse_entities`` validates for the loader, which imports this module; nothing here imports the loader.
"""

from __future__ import annotations

import json
import random
import re
import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable

from imnot.engine.bodies import is_xml, xml_escape

_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_PLACEHOLDER = re.compile(r"\{\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*(?:\(([^(){}]*)\))?\s*\}\}")
_OFFSET = re.compile(r"([+-]?\d+)\s*([mhdw])")
_UNITS = {"m": "minutes", "h": "hours", "d": "days", "w": "weeks"}
_ENTITY_KEYS = {"key", "values", "payloads", "variants"}
RESERVED_NAMES = {"request_id"}  # a templating placeholder

_FIRST_NAMES = (
    "Ana Bruno Carla Diego Elena Felix Grace Hugo Ines Jonas Karim Lucia Mei Noah Olga Priya Rosa Sven".split()
)
_LAST_NAMES = (
    "Almeida Becker Costa Dubois Eriksen Ferrari Garcia Haddad Ito Jensen Kaya Lopez Moreau Novak Silva".split()
)


@dataclass(frozen=True)
class Entity:
    name: str
    key: str  # the value that identifies it: in payload_by maps, and to replace it in a list
    values: dict[str, Any]
    payloads: dict[str, Any]  # by datapoint name
    variants: dict[str, dict[str, Any]]


@dataclass(frozen=True)
class Item:
    """One generated entity."""

    seed: str
    values: dict[str, Any]
    payloads: dict[str, Any]


# ---------------------------------------------------------------------------
# Generators: (random source, arguments as text, values so far) -> value
# ---------------------------------------------------------------------------


def _number(text: str, values: dict[str, Any]) -> float:
    value = values[text] if text in values else text
    if isinstance(value, bool):
        raise ValueError(f"{text!r} is not a number")
    return float(value)


def _whole(text: str, values: dict[str, Any]) -> int:
    number = _number(text, values)
    if number != int(number):
        raise ValueError(f"{text!r} is not a whole number")
    return int(number)


def _length(args: list[str], values: dict[str, Any]) -> int:
    (text,) = args
    length = _whole(text, values)
    if not 1 <= length <= 100:
        raise ValueError("the length goes from 1 to 100")
    return length


def _offset(text: str, values: dict[str, Any]) -> timedelta:
    match = _OFFSET.fullmatch(text)
    if match:
        return timedelta(**{_UNITS[match.group(2)]: int(match.group(1))})
    return timedelta(days=_whole(text, values))  # the name of a value, or a bare number: days


def _date(rng: random.Random, args: list[str], values: dict[str, Any]) -> str:
    start, offset = args
    text = values.get(start, start)
    if not isinstance(text, str):
        raise ValueError(f"{start!r} is not a date")
    if len(text) == 10:
        return (datetime.fromisoformat(text) + _offset(offset, values)).date().isoformat()
    return (datetime.fromisoformat(text) + _offset(offset, values)).isoformat().replace("+00:00", "Z")


def _today(rng: random.Random, args: list[str], values: dict[str, Any]) -> str:
    today: date = datetime.now(timezone.utc).date()
    return (today + sum((_offset(a, values) for a in args), timedelta())).isoformat()


def _now(rng: random.Random, args: list[str], values: dict[str, Any]) -> str:
    now = datetime.now(timezone.utc) + sum((_offset(a, values) for a in args), timedelta())
    return now.strftime("%Y-%m-%dT%H:%M:%SZ")


def _int(rng: random.Random, args: list[str], values: dict[str, Any]) -> int:
    low, high = (_whole(a, values) for a in args)
    return rng.randint(low, high)


def _decimal(rng: random.Random, args: list[str], values: dict[str, Any]) -> float:
    low, high = (_number(a, values) for a in args)
    return round(rng.uniform(low, high), 2)


def _multiply(rng: random.Random, args: list[str], values: dict[str, Any]) -> int | float:
    first, second = (_number(a, values) for a in args)
    result = round(first * second, 2)
    return int(result) if result == int(result) else result


def _choice(rng: random.Random, args: list[str], values: dict[str, Any]) -> Any:
    if not args:
        raise ValueError("it needs at least one option")
    picked = rng.choice(args)
    return values.get(picked, picked)


def _chars(alphabet: str) -> Callable:
    return lambda rng, args, values: "".join(rng.choice(alphabet) for _ in range(_length(args, values)))


def _plain(make: Callable[[random.Random], Any]) -> Callable:
    def generator(rng: random.Random, args: list[str], values: dict[str, Any]) -> Any:
        if args:
            raise ValueError("it takes no arguments")
        return make(rng)

    return generator


GENERATORS: dict[str, Callable] = {
    "uuid": _plain(lambda rng: str(uuid.UUID(int=rng.getrandbits(128), version=4))),
    "digits": _chars("0123456789"),
    "letters": _chars("ABCDEFGHIJKLMNOPQRSTUVWXYZ"),
    "int": _int,
    "decimal": _decimal,
    "multiply": _multiply,
    "choice": _choice,
    "first_name": _plain(lambda rng: rng.choice(_FIRST_NAMES)),
    "last_name": _plain(lambda rng: rng.choice(_LAST_NAMES)),
    "email": _plain(lambda rng: f"guest{rng.randrange(10**8):08}@example.com"),
    "today": _today,
    "now": _now,
    "date": _date,
}


# ---------------------------------------------------------------------------
# Rendering
# ---------------------------------------------------------------------------


def _render(value: Any, resolve: Callable[[re.Match[str]], Any]) -> Any:
    """Replace the placeholders of every string in *value*. *resolve* may return the match to leave it as is."""
    if isinstance(value, dict):
        return {k: _render(v, resolve) for k, v in value.items()}
    if isinstance(value, list):
        return [_render(v, resolve) for v in value]
    if isinstance(value, (date, datetime)):  # YAML reads an unquoted 2027-01-31 as a date
        return value.isoformat()
    if not isinstance(value, str):
        return value
    whole = _PLACEHOLDER.fullmatch(value.strip())
    if whole:
        found = resolve(whole)
        return value if found is whole else found

    xml = is_xml(value)

    def text(match: re.Match[str]) -> str:
        found = resolve(match)
        if found is match:
            return match.group(0)
        if xml:
            return xml_escape(found)
        return found if isinstance(found, str) else json.dumps(found)

    return _PLACEHOLDER.sub(text, value)


def generate(entity: Entity, seed: str, overrides: dict[str, Any] | None = None, variant: str | None = None) -> Item:
    """A new *entity*: its values (then *variant*'s, then *overrides*) and the payloads made with them.

    Raises ValueError for an unknown variant or value, or a value a generator cannot use.
    """
    overrides = overrides or {}
    if variant is not None and variant not in entity.variants:
        raise ValueError(f"'{entity.name}' has no variant '{variant}'. It has: {sorted(entity.variants)}")
    unknown = sorted(set(overrides) - set(entity.values))
    if unknown:
        raise ValueError(f"'{entity.name}' has no value named {unknown}. It has: {sorted(entity.values)}")
    templates = {**entity.values, **(entity.variants[variant] if variant else {})}
    values: dict[str, Any] = {}
    for name in entity.values:
        if name in overrides:
            values[name] = overrides[name]  # as given: braces in it are data
            continue
        rng = random.Random(f"{seed}:{name}")  # nosec B311 — test data, not a secret

        def resolve(match: re.Match[str], rng: random.Random = rng, name: str = name) -> Any:
            called, args = match.group(1), match.group(2)
            if args is None and called in values:
                return values[called]
            if called not in GENERATORS:
                raise ValueError(
                    f"value '{name}': unknown '{called}'. It is not a value defined above it, "
                    f"nor one of {list(GENERATORS)}"
                )
            try:
                return GENERATORS[called](
                    rng, [a.strip() for a in args.split(",")] if (args or "").strip() else [], values
                )
            except (ValueError, TypeError, OverflowError) as exc:
                raise ValueError(f"value '{name}': cannot use {match.group(0)} ({exc})") from None

        values[name] = _render(templates[name], resolve)

    def value_of(match: re.Match[str]) -> Any:
        name = match.group(1)
        return match if name in RESERVED_NAMES or match.group(2) is not None else values[name]

    return Item(seed, values, _render(entity.payloads, value_of))


def merge_payload(entity: Entity, datapoint: str, payload_by: bool, is_list: bool, current: Any, item: Item) -> Any:
    """What *datapoint* should store with *item* in it, next to the ones already there.

    A ``payload_by`` map gets it under its key, and a ``paginated`` list gets it at the end, or in the place of
    the one with the same key. Any other datapoint holds a single payload, which is replaced.
    """
    new = item.payloads[datapoint]
    if payload_by:
        return {**(current if isinstance(current, dict) else {}), str(item.values[entity.key]): new}
    if not is_list:
        return new
    items = list(current) if isinstance(current, list) else []
    fields = [k for k, v in entity.payloads[datapoint].items() if _is_key(v, entity.key)]
    for i, old in enumerate(items):
        if fields and isinstance(old, dict) and all(old.get(f) == new[f] for f in fields):
            items[i] = new
            return items
    return [*items, new]


def _is_key(template: Any, key: str) -> bool:
    match = _PLACEHOLDER.fullmatch(template.strip()) if isinstance(template, str) else None
    return match is not None and match.group(1) == key and match.group(2) is None


# ---------------------------------------------------------------------------
# YAML
# ---------------------------------------------------------------------------


def parse_entities(raw: Any, where: str, payload_datapoints: dict[str, bool]) -> dict[str, Entity]:
    """Validate ``entities:``. *payload_datapoints*: those that take a payload → whether it is a list."""
    if not isinstance(raw, dict) or not raw:
        raise ValueError(f"{where}: 'entities' must be a mapping of entity name to its definition (got {raw!r})")
    return {name: _parse_entity(name, spec, where, payload_datapoints) for name, spec in raw.items()}


def _parse_entity(name: Any, spec: Any, where: str, payload_datapoints: dict[str, bool]) -> Entity:
    where = f"{where}: entity '{name}'"
    if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9._-]{1,64}", name):
        raise ValueError(f"{where}: the name must be up to 64 letters, digits, '.', '_' or '-'")
    if not isinstance(spec, dict) or set(spec) - _ENTITY_KEYS:
        raise ValueError(f"{where} must be a mapping with keys {sorted(_ENTITY_KEYS)} (got {spec!r})")
    values, payloads, variants = spec.get("values"), spec.get("payloads"), spec.get("variants") or {}
    if not isinstance(values, dict) or not values:
        raise ValueError(f"{where}: 'values' is required: a mapping of name to value")
    for value_name in values:
        if not isinstance(value_name, str) or not _NAME.fullmatch(value_name) or value_name in RESERVED_NAMES:
            raise ValueError(f"{where}: a value cannot be named {value_name!r}: use letters, digits and '_'")
    key = spec.get("key", next(iter(values)))
    if key not in list(values):
        raise ValueError(f"{where}: 'key' must be one of its values {list(values)} (got {key!r})")
    if not isinstance(payloads, dict) or not payloads:
        raise ValueError(f"{where}: 'payloads' is required: a mapping of datapoint to payload")
    for datapoint, payload in payloads.items():
        if datapoint not in payload_datapoints:
            raise ValueError(
                f"{where}: 'payloads' names '{datapoint}', which is not a datapoint with a payload. "
                f"Those are {sorted(payload_datapoints)}"
            )
        if payload_datapoints[datapoint] and not isinstance(payload, dict):
            raise ValueError(
                f"{where}: payload '{datapoint}' must be one item of the list, a mapping (got {payload!r})"
            )
        used = {m.group(1) for m in _PLACEHOLDER.finditer(json.dumps(payload, default=str)) if m.group(2) is None}
        unknown = sorted(used - set(values) - RESERVED_NAMES)
        if unknown:
            raise ValueError(f"{where}: payload '{datapoint}' uses {unknown}, not in 'values': {list(values)}")
    if not isinstance(variants, dict) or not all(isinstance(v, dict) for v in variants.values()):
        raise ValueError(f"{where}: 'variants' must be a mapping of variant name to the values it changes")
    for variant, changes in variants.items():
        unknown = sorted(set(changes) - set(values), key=str)
        if unknown:
            raise ValueError(f"{where}: variant '{variant}' changes {unknown}, not in 'values': {list(values)}")
    entity = Entity(name, key, values, payloads, variants)
    for variant in (None, *variants):  # a wrong generator or argument fails here, not in the middle of a test
        try:
            json.dumps(generate(entity, "check", variant=variant).payloads)
        except (ValueError, TypeError) as exc:
            raise ValueError(f"{where}: {f'variant {variant!r}: ' if variant else ''}{exc}") from None
    return entity
