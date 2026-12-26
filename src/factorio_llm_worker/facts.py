"""Versioned fact layer (L1) + FactResolver (P1).

Facts live in knowledge/facts.json with evidence and a status; planners
must not silently guess a number. The resolver answers PRESENT / ABSENT /
UNSUPPORTED / ERROR / INCOMPLETE for each requested key, checking the
store first, then an optional live probe (describe_prototype), and
refusing version-mismatched or non-verified facts instead of passing
them off as known. See docs/05-planner-knowledge.md.

Version compatibility is by major.minor; a fact scoped to another
major.minor is INCOMPLETE (version_mismatch), not silently reused.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable

FACT_STATUSES = ("verified", "documented", "inferred", "assumed", "unknown", "conflicting", "stale")
USABLE_STATUSES = ("verified", "documented", "inferred")
PRESENCES = ("PRESENT", "ABSENT", "UNSUPPORTED", "ERROR", "INCOMPLETE")

FACTS_PATH = Path(__file__).resolve().parents[2] / "knowledge" / "facts.json"


def _is_num(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _major_minor(version: Any) -> str | None:
    if not isinstance(version, str):
        return None
    parts = version.split(".")
    if len(parts) < 2 or not parts[0].isdigit() or not parts[1].isdigit():
        return None
    return f"{parts[0]}.{parts[1]}"


@dataclass(frozen=True)
class Fact:
    key: str
    value: Any
    unit: str | None = None
    factorio_version: str | None = None
    evidence: str = ""
    status: str = "unknown"
    regression_test: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "key": self.key, "value": self.value, "unit": self.unit,
            "factorio_version": self.factorio_version, "evidence": self.evidence,
            "status": self.status, "regression_test": self.regression_test,
        }


@dataclass(frozen=True)
class EnvironmentFingerprint:
    factorio_version: str
    protocol_version: int | None = None
    mod_version: str | None = None

    @property
    def major_minor(self) -> str | None:
        return _major_minor(self.factorio_version)


def version_compatible(env: EnvironmentFingerprint, fact: Fact) -> bool:
    fact_mm = _major_minor(fact.factorio_version)
    return fact_mm is not None and fact_mm == env.major_minor


def load_facts(path: Path = FACTS_PATH) -> list[Fact]:
    """Load and validate knowledge/facts.json. Raises ValueError on schema errors."""
    data = json.loads(Path(path).read_text())
    entries = data.get("facts") if isinstance(data, dict) else None
    if not isinstance(entries, list) or not entries:
        raise ValueError(f"invalid facts file: {path}")
    facts: list[Fact] = []
    seen: set[str] = set()
    for entry in entries:
        if not isinstance(entry, dict) or not entry.get("key") or entry["key"] in seen:
            raise ValueError(f"invalid or duplicate fact entry: {entry!r}")
        seen.add(entry["key"])
        if "value" not in entry:
            raise ValueError(f"fact {entry['key']!r} missing value")
        if entry.get("status") not in FACT_STATUSES:
            raise ValueError(f"fact {entry['key']!r} has invalid status {entry.get('status')!r}")
        if not entry.get("evidence"):
            raise ValueError(f"fact {entry['key']!r} missing evidence")
        facts.append(Fact(
            key=entry["key"], value=entry["value"], unit=entry.get("unit"),
            factorio_version=entry.get("factorio_version"), evidence=entry["evidence"],
            status=entry["status"], regression_test=entry.get("regression_test"),
        ))
    return facts


@dataclass
class Resolution:
    key: str
    presence: str
    value: Any = None
    fact_status: str | None = None
    reason: str | None = None
    source: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {"key": self.key, "presence": self.presence, "value": self.value,
                "fact_status": self.fact_status, "reason": self.reason, "source": self.source}


def resolve_facts(
    requested: Iterable[str],
    *,
    store: list[Fact] | None = None,
    fingerprint: EnvironmentFingerprint,
    probe: Callable[[str], Any] | None = None,
) -> dict[str, Resolution]:
    """Resolve each requested key: store first, then optional live probe.

    A probe returns a value or None (ABSENT); raising means ERROR.
    Probed values are reported as status "verified" with source "probe".
    """
    by_key = {f.key: f for f in (store or load_facts())}
    out: dict[str, Resolution] = {}
    for key in requested:
        fact = by_key.get(key)
        if fact is not None:
            if not version_compatible(fingerprint, fact):
                out[key] = Resolution(key, "INCOMPLETE", reason="version_mismatch", fact_status=fact.status, source="store")
                continue
            if fact.status not in USABLE_STATUSES:
                out[key] = Resolution(key, "INCOMPLETE", reason=f"fact_status:{fact.status}", fact_status=fact.status, source="store")
                continue
            out[key] = Resolution(key, "PRESENT", value=fact.value, fact_status=fact.status, source="store")
            continue
        if probe is not None:
            try:
                value = probe(key)
            except Exception as exc:
                out[key] = Resolution(key, "ERROR", reason=f"probe_error: {exc}", source="probe")
                continue
            if value is None:
                out[key] = Resolution(key, "ABSENT", reason="probe returned no value", source="probe")
            elif _is_num(value) or isinstance(value, (str, dict, list)):
                out[key] = Resolution(key, "PRESENT", value=value, fact_status="verified", source="probe")
            else:
                out[key] = Resolution(key, "UNSUPPORTED", reason=f"unsupported probed type {type(value).__name__}", source="probe")
            continue
        out[key] = Resolution(key, "ABSENT", reason="no fact in store and no probe supplied")
    return out


def missing_keys(resolutions: dict[str, Resolution]) -> list[str]:
    return [k for k, r in resolutions.items() if r.presence != "PRESENT"]


def _footprint_from_selection_box(box: Any) -> int | None:
    if not isinstance(box, dict):
        return None
    lt, rb = box.get("left_top"), box.get("right_bottom")
    if not isinstance(lt, dict) or not isinstance(rb, dict):
        return None
    if not all(_is_num(v) for v in (rb.get("x"), rb.get("y"), lt.get("x"), lt.get("y"))):
        return None
    extent_w = round(float(rb["x"]) - float(lt["x"]))
    extent_h = round(float(rb["y"]) - float(lt["y"]))
    if extent_w < 1 or extent_h < 1:
        return None
    return max(extent_w, extent_h)


def facts_from_describe_prototype(payload: dict[str, Any]) -> dict[str, Any]:
    """Normalize a describe_prototype payload into fact-key -> value entries.

    Only fields actually present produce entries; absent fields are missing.
    """
    if not isinstance(payload, dict):
        return {}
    name = payload.get("name")
    facts_data = payload.get("facts")
    if not isinstance(name, str) or not isinstance(facts_data, dict):
        return {}
    out: dict[str, Any] = {}
    if _is_num(facts_data.get("mining_speed")):
        out[f"drill.{name}.mining_speed"] = facts_data["mining_speed"]
    if _is_num(facts_data.get("energy_usage")):
        out[f"drill.{name}.energy_usage"] = facts_data["energy_usage"]
    if _is_num(facts_data.get("mining_area")):
        out[f"{name}.mining_area"] = facts_data["mining_area"]
    if _is_num(facts_data.get("max_distance")):
        out[f"belt.{name}.max_underground_distance"] = facts_data["max_distance"]
    if _is_num(facts_data.get("construction_radius")):
        out[f"roboport.construction_radius"] = facts_data["construction_radius"]
    if _is_num(facts_data.get("logistic_radius")):
        out[f"roboport.logistic_radius"] = facts_data["logistic_radius"]
    footprint = _footprint_from_selection_box(facts_data.get("selection_box"))
    if footprint is not None:
        out[f"{name}.footprint"] = footprint
    if isinstance(payload.get("selection_box"), dict):
        top = _footprint_from_selection_box(payload["selection_box"])
        if top is not None:
            out.setdefault(f"{name}.footprint", top)
    return out


def fact_value_from_mapping(facts: dict[str, Any] | None, key: str) -> tuple[Any, str | None] | None:
    """Read a fact value from a caller mapping (raw or {value, status} dicts)."""
    if not isinstance(facts, dict) or key not in facts:
        return None
    raw = facts[key]
    if isinstance(raw, dict):
        if "value" not in raw:
            return None
        status = raw.get("status")
        if isinstance(status, str) and status not in USABLE_STATUSES:
            return None
        return raw["value"], status
    if _is_num(raw) or isinstance(raw, str):
        return raw, None
    return None
