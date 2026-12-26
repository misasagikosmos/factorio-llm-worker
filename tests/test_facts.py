"""P1 fact layer tests: facts.json, FactResolver, describe_prototype pipe, planner integration."""

import json
from pathlib import Path

import pytest

from factorio_llm_worker.facts import (
    EnvironmentFingerprint, Fact, facts_from_describe_prototype, load_facts,
    missing_keys, resolve_facts,
)
from factorio_llm_worker.tools.planning import plan_mine, plan_station

ENV = EnvironmentFingerprint(factorio_version="2.1.28", protocol_version=1)


def _survey():
    return {"resources": [{"name": "iron-ore", "tiles": 10, "total_amount": 100, "min_amount": 1, "max_amount": 9,
                            "bbox": {"left_top": {"x": 0, "y": 0}, "right_bottom": {"x": 20, "y": 5}}}]}


def test_seed_facts_load_and_are_usable():
    facts = load_facts()
    assert facts
    by_key = {f.key: f for f in facts}
    assert by_key["electric-mining-drill.footprint"].value == 3
    assert by_key["roboport.construction_radius"].value == 55
    # mining_area is 5x5 on a 3x3 footprint (vanilla prototype data,
    # user-confirmed 2026-12-25); LuaEntityPrototype still does not
    # expose it in 2.1.28, so it stays "documented", not "verified".
    assert by_key["electric-mining-drill.mining_area"].value == 5
    assert by_key["electric-mining-drill.mining_area"].status == "documented"
    assert by_key["drill.electric-mining-drill.mining_speed"].value == 0.5
    assert by_key["express-transport-belt.lanes"].value == 2
    assert all(f.status in ("verified", "documented", "inferred") for f in facts)
    assert all(f.evidence for f in facts)


def test_load_facts_rejects_bad_status(tmp_path):
    bad = tmp_path / "facts.json"
    bad.write_text(json.dumps({"facts": [{"key": "x", "value": 1, "status": "maybe", "evidence": "e"}]}))
    with pytest.raises(ValueError, match="invalid status"):
        load_facts(bad)


def test_resolver_present_from_store():
    resolved = resolve_facts(["electric-mining-drill.footprint"], fingerprint=ENV)
    assert resolved["electric-mining-drill.footprint"].presence == "PRESENT"
    assert resolved["electric-mining-drill.footprint"].value == 3
    assert resolved["electric-mining-drill.footprint"].source == "store"


def test_resolver_version_mismatch_is_incomplete():
    old_env = EnvironmentFingerprint(factorio_version="2.0.66")
    resolved = resolve_facts(["electric-mining-drill.footprint"], fingerprint=old_env)
    assert resolved["electric-mining-drill.footprint"].presence == "INCOMPLETE"
    assert resolved["electric-mining-drill.footprint"].reason == "version_mismatch"


def test_resolver_missing_without_probe_is_absent():
    resolved = resolve_facts(["no.such.fact"], fingerprint=ENV)
    assert resolved["no.such.fact"].presence == "ABSENT"
    assert missing_keys(resolved) == ["no.such.fact"]


def test_resolver_non_usable_status_is_incomplete():
    store = [Fact(key="x", value=1, status="assumed", evidence="guess", factorio_version="2.1.28")]
    resolved = resolve_facts(["x"], store=store, fingerprint=ENV)
    assert resolved["x"].presence == "INCOMPLETE"
    assert resolved["x"].reason == "fact_status:assumed"


def test_resolver_probe_present_absent_and_error():
    def probe(key):
        if key == "boom":
            raise RuntimeError("rcon down")
        return 42 if key == "present" else None

    resolved = resolve_facts(["present", "absent", "boom"], store=[], fingerprint=ENV, probe=probe)
    assert resolved["present"].presence == "PRESENT" and resolved["present"].value == 42
    assert resolved["present"].source == "probe"
    assert resolved["absent"].presence == "ABSENT"
    assert resolved["boom"].presence == "ERROR"


def test_facts_from_describe_prototype_maps_drill():
    payload = {
        "name": "electric-mining-drill",
        "facts": {
            "mining_speed": 1.0, "energy_usage": 0.09,
            "selection_box": {"left_top": {"x": -1.5, "y": -1.5}, "right_bottom": {"x": 1.5, "y": 1.5}},
        },
    }
    facts = facts_from_describe_prototype(payload)
    assert facts["drill.electric-mining-drill.mining_speed"] == 1.0
    assert facts["electric-mining-drill.footprint"] == 3


def test_facts_from_describe_prototype_maps_belt():
    facts = facts_from_describe_prototype({"name": "express-transport-belt", "facts": {"max_distance": 9}})
    assert facts == {"belt.express-transport-belt.max_underground_distance": 9}
    # absent fields never guessed
    assert facts_from_describe_prototype({"name": "x", "facts": {}}) == {}
    assert facts_from_describe_prototype({"facts": {"mining_speed": 1}}) == {}


def test_plan_mine_uses_fact_values_and_reports_source():
    plan = plan_mine(resources=_survey(), facts={
        "electric-mining-drill.footprint": {"value": 3, "status": "verified"},
        "express-transport-belt.throughput": 45.0,
        "roboport.construction_radius": 55.0,
    })
    by_key = {a["key"]: a for a in plan["assumptions"]}
    assert by_key["electric-mining-drill.footprint"]["source"] == "fact"
    assert by_key["roboport.construction_radius"]["value"] == 55.0
    assert plan["fact_summary"]["from_facts"] == 3
    assert plan["fact_summary"]["assumed"] == 4  # substation radius + pole spacing + mining_area + lanes still assumed


def test_plan_mine_without_facts_reports_assumed_defaults():
    plan = plan_mine(resources=_survey())
    assert plan["fact_summary"]["assumed"] == 7  # includes express-transport-belt.lanes
    assert plan["fact_summary"]["from_facts"] == 0
    assert any("assumed defaults" in w for w in plan["warnings"])
    assert len(plan["drills"]) > 0  # fallback behaviour unchanged (footprint 3)


def test_plan_mine_explicit_param_beats_fact():
    plan = plan_mine(resources=_survey(), drill_footprint=3,
                     facts={"electric-mining-drill.footprint": 5})
    by_key = {a["key"]: a for a in plan["assumptions"]}
    assert by_key["electric-mining-drill.footprint"]["source"] == "caller_param"
    assert by_key["electric-mining-drill.footprint"]["value"] == 3


def test_plan_mine_non_usable_fact_status_falls_back_to_assumed():
    plan = plan_mine(resources=_survey(),
                     facts={"electric-mining-drill.footprint": {"value": 5, "status": "assumed"}})
    by_key = {a["key"]: a for a in plan["assumptions"]}
    assert by_key["electric-mining-drill.footprint"]["source"] == "assumed_default"
    assert by_key["electric-mining-drill.footprint"]["value"] == 3


def test_plan_station_uses_fact_capacity():
    plan = plan_station(threshold=960, wagon_count=2, facts={"cargo-wagon.capacity": 2000})
    assert plan["capacity"]["per_wagon"] == 2000
    by_key = {a["key"]: a for a in plan["assumptions"]}
    assert by_key["cargo-wagon.capacity"]["source"] == "fact"
    plan2 = plan_station(threshold=960, wagon_count=2, facts={"cargo-wagon.capacity": 1000})
    assert plan2["capacity"]["wagons_for_threshold"] == 1
    assert any("assumed defaults" in w for w in plan2["warnings"])  # spacing still assumed
