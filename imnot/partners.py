"""
Core partner registration logic, shared by the CLI and the HTTP admin endpoint.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from importlib.resources import files
from pathlib import Path
from typing import Any

import yaml

from imnot.loader.yaml_loader import _RESPONSE_KEYS, PartnerDef, parse_partner_yaml

_SAFE_NAME = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")


def is_safe_partner_name(name: str) -> bool:
    """Partner names are letters, digits, '-' and '_', 1-64 chars: safe as a directory name."""
    return bool(_SAFE_NAME.match(name))


@dataclass
class RegisterResult:
    partner: PartnerDef
    created: bool  # True = new file written, False = overwritten
    dest_file: Path


def validate_partner_yaml(yaml_text: str) -> PartnerDef:
    """Parse *yaml_text* strictly and check the partner name. Raises yaml.YAMLError / ValueError."""
    partner = parse_partner_yaml(yaml_text, strict=True)
    if not _SAFE_NAME.match(partner.partner):
        raise ValueError(
            f"Partner name '{partner.partner}' is invalid. "
            "Use only letters, digits, hyphens, and underscores (max 64 chars)."
        )
    return partner


def register_partner(
    yaml_text: str,
    partners_dir: Path,
    force: bool = False,
    dry_run: bool = False,
) -> RegisterResult:
    """Validate *yaml_text* and write it to *partners_dir/<name>/partner.yaml*.

    Raises:
        yaml.YAMLError / ValueError  — invalid YAML or schema validation error.
        FileExistsError              — partner already exists and *force* is False.
    """
    partner = validate_partner_yaml(yaml_text)

    dest_dir = partners_dir / partner.partner
    # Guard against path traversal — pathlib does not resolve '..' in '/' joins.
    try:
        dest_dir.resolve().relative_to(partners_dir.resolve())
    except ValueError:
        raise ValueError(f"Partner name '{partner.partner}' would escape the partners directory.")
    dest_file = dest_dir / "partner.yaml"
    file_exists = dest_file.exists()

    if file_exists and not force:
        raise FileExistsError(f"partners/{partner.partner}/partner.yaml already exists. Use --force to overwrite.")
    # The parsed partner points at its real file, like the ones load_partners returns, so reload can
    # tell "file exists but no longer loads" from "file deleted".
    partner.source_path = dest_file

    if not dry_run:
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest_file.write_text(yaml_text, encoding="utf-8")

    return RegisterResult(
        partner=partner,
        created=False if dry_run else not file_exists,
        dest_file=dest_file,
    )


def dropped_fields(old_yaml: str, new_yaml: str) -> list[str]:
    """Return the fields present in *old_yaml* that *new_yaml* would silently lose.

    Used by the Builder's edit mode, which regenerates partner.yaml from a form that does
    not round-trip every field. Only removals count, not changed values. Datapoints are
    matched by name and endpoints by ``(method, path, step, match)``, falling back to position;
    a datapoint missing from *new_yaml* is treated as removed on purpose, not as a drop.
    """
    old = yaml.safe_load(old_yaml)
    new = yaml.safe_load(new_yaml)
    if not isinstance(old, dict) or not isinstance(new, dict):
        return []

    dropped: list[str] = []
    _diff_keys(old, new, "", dropped, skip={"datapoints"})

    new_dps = {dp.get("name"): dp for dp in new.get("datapoints") or [] if isinstance(dp, dict)}
    for old_dp in old.get("datapoints") or []:
        if not isinstance(old_dp, dict) or old_dp.get("name") not in new_dps:
            continue
        new_dp = new_dps[old_dp["name"]]
        where = f"datapoints[{old_dp['name']}]"
        _diff_keys(old_dp, new_dp, where, dropped, skip={"endpoints"})

        new_eps = [ep for ep in new_dp.get("endpoints") or [] if isinstance(ep, dict)]
        by_key = {_endpoint_key(ep): ep for ep in new_eps}
        for i, old_ep in enumerate(old_dp.get("endpoints") or []):
            if not isinstance(old_ep, dict):
                continue
            new_ep = by_key.get(_endpoint_key(old_ep)) or (new_eps[i] if i < len(new_eps) else None)
            label = f"{str(old_ep.get('method', '')).upper()} {old_ep.get('path', '')}".strip()
            if new_ep is None:
                # e.g. a second endpoint the Builder form can't show (it edits one per datapoint)
                dropped.append(f"{where}.endpoints[{label}]")
                continue
            _diff_keys(old_ep, new_ep, f"{where}.endpoints[{label}]", dropped)
    return dropped


def _endpoint_key(ep: dict) -> tuple:
    return (str(ep.get("method", "")).upper(), ep.get("path"), ep.get("step"), repr(ep.get("match")))


def _diff_keys(old: dict, new: dict, where: str, out: list[str], skip: set[str] = frozenset()) -> None:
    for key, old_val in old.items():
        if key in skip:
            continue
        path = f"{where}.{key}" if where else str(key)
        if key not in new:
            out.append(path)
        elif isinstance(old_val, dict) and isinstance(new[key], dict):
            _diff_keys(old_val, new[key], path, out)


# Keys the Builder form never writes. When the Builder saves an existing partner with
# merge_from, these are carried over from the current file (see merge_unmanaged_fields).
# Everything else is the form's to decide, so a field the user removed in the form stays removed.
_UNMANAGED_DATAPOINT_KEYS = {"description", "webhook"}
_UNMANAGED_PARTNER_KEYS = {"rate_limits", "entities"}
_UNMANAGED_ENDPOINT_KEYS = {"validate", "delay_ms", "fail", "rate_limit_cost", "match"}
_UNMANAGED_RESPONSE_KEYS = {
    "headers",
    "payload_by",
    "pending",
    "callback_method",
    "callback_headers",
    "callback_signature",
    "callback_retries",
}
_UNMANAGED_RESPONSE_KEYS_BY_PATTERN = {"polling": {"body"}, "callback": {"body"}}  # the form only edits a static body
_SUBMIT_KEYS = {"generates_id", "id_header", "id_header_value", "id_body_field"}  # the form has them in step 1 only


def merge_unmanaged_fields(old_yaml: str, new_yaml: str) -> str:
    """Return *new_yaml* plus the fields of *old_yaml* the Builder form does not manage.

    Datapoints are matched by name and endpoints like ``dropped_fields`` does. Comments are not
    kept (the file is re-serialised). If either side is not a mapping, *new_yaml* is returned as is.
    """
    old = yaml.safe_load(old_yaml)
    new = yaml.safe_load(new_yaml)
    if not isinstance(old, dict) or not isinstance(new, dict):
        return new_yaml

    _carry(old, new, _UNMANAGED_PARTNER_KEYS)
    old_dps = {dp.get("name"): dp for dp in old.get("datapoints") or [] if isinstance(dp, dict)}
    for new_dp in new.get("datapoints") or []:
        old_dp = old_dps.get(new_dp.get("name")) if isinstance(new_dp, dict) else None
        if old_dp is None:
            continue
        _carry(old_dp, new_dp, _UNMANAGED_DATAPOINT_KEYS)
        pattern = new_dp.get("pattern")
        old_eps = [ep for ep in old_dp.get("endpoints") or [] if isinstance(ep, dict)]
        by_key = {_endpoint_key(ep): ep for ep in old_eps}
        for i, new_ep in enumerate(new_dp.get("endpoints") or []):
            if not isinstance(new_ep, dict):
                continue
            old_ep = by_key.get(_endpoint_key(new_ep)) or (old_eps[i] if i < len(old_eps) else None)
            if old_ep is None:
                continue
            _carry(old_ep, new_ep, _UNMANAGED_ENDPOINT_KEYS)
            old_limit = old_ep.get("rate_limit")
            if isinstance(old_limit, list) or (isinstance(old_limit, dict) and "limit" in old_limit):
                _carry(old_ep, new_ep, {"rate_limit"})  # the form only shows (and removes) requests_per_minute
            old_resp, new_resp = old_ep.get("response"), new_ep.get("response")
            if isinstance(old_resp, dict) and isinstance(new_resp, dict):
                keys = _UNMANAGED_RESPONSE_KEYS | _UNMANAGED_RESPONSE_KEYS_BY_PATTERN.get(pattern, set())
                # Only keys the (possibly changed) pattern accepts, or a pattern switch in the form
                # would carry e.g. static `headers` into a fetch response and fail strict validation.
                _carry(old_resp, new_resp, keys & _RESPONSE_KEYS.get(pattern, set()))
                same_route = [old_ep.get(k) for k in ("method", "path")] == [new_ep.get(k) for k in ("method", "path")]
                if pattern == "polling" and i > 0 and same_route:  # another submit of the same job result
                    _carry(old_resp, new_resp, _SUBMIT_KEYS)
    return yaml.safe_dump(new, sort_keys=False, allow_unicode=True)


def _carry(old: dict, new: dict, keys: set[str]) -> None:
    for key in keys:
        if key in old and key not in new:
            new[key] = old[key]


def write_payloads(partner_dir: Path, payloads: dict[str, Any]) -> None:
    """Make ``payloads/`` of *partner_dir* hold exactly *payloads*, one ``<datapoint>.json`` each.

    Files of an earlier version go away: one with no datapoint makes `imnot validate` fail.
    """
    payloads_dir = partner_dir / "payloads"
    for old in [*payloads_dir.glob("*.json"), *payloads_dir.glob("*.xml")]:
        if old.stem not in payloads or old.suffix == ".xml":
            old.unlink()
    if payloads:
        payloads_dir.mkdir(exist_ok=True)
    for name, payload in payloads.items():
        text = json.dumps(payload, indent=2, ensure_ascii=False)
        (payloads_dir / f"{name}.json").write_text(text + "\n", encoding="utf-8")


# ---------------------------------------------------------------------------
# Example partners (`imnot init` and POST /imnot/admin/partners/examples)
# ---------------------------------------------------------------------------

# Bundled in the wheel under imnot/examples/<name>/. Together they cover the six patterns.
EXAMPLE_PARTNERS = [
    ("staylink", "oauth + polling"),
    ("bookingco", "static + fetch"),
    ("ratesync", "callback + paginated"),
]


def example_partner_files(name: str) -> tuple[str, dict[str, str]]:
    """The bundled example *name*: its partner.yaml text and ``{file name: text}`` of ``payloads/*.json``."""
    source = files("imnot.examples").joinpath(name)
    yaml_text = source.joinpath("partner.yaml").read_text(encoding="utf-8")
    payloads_dir = source.joinpath("payloads")
    payloads: dict[str, str] = {}
    if payloads_dir.is_dir():
        for item in sorted(payloads_dir.iterdir(), key=lambda x: x.name):
            if item.name.endswith(".json"):
                payloads[item.name] = item.read_text(encoding="utf-8")
    return yaml_text, payloads


def write_example_partner(name: str, partners_dir: Path) -> list[Path]:
    """Write the example *name* under *partners_dir* (partner.yaml, then its payload files)."""
    yaml_text, payloads = example_partner_files(name)
    dest_dir = partners_dir / name
    dest_dir.mkdir(parents=True)
    written = [dest_dir / "partner.yaml"]
    written[0].write_text(yaml_text, encoding="utf-8")
    if payloads:
        (dest_dir / "payloads").mkdir()
        for file_name, text in payloads.items():
            written.append(dest_dir / "payloads" / file_name)
            written[-1].write_text(text, encoding="utf-8")
    return written


def load_example_partner(name: str) -> tuple[PartnerDef, str]:
    """Parse the example *name* straight from the package, with its payloads as ``seed_payloads``.

    Returns ``(partner, partner.yaml text)``. Nothing is read from or written to a partners directory.
    """
    yaml_text, payloads = example_partner_files(name)
    partner = parse_partner_yaml(yaml_text)
    partner.seed_payloads = {Path(file_name).stem: json.loads(text) for file_name, text in payloads.items()}
    return partner, yaml_text
