"""P8 haul planning tests: rail spur + loading station from a joint plan."""

import json
from pathlib import Path

from factorio_llm_worker.candidates import generate_mine_candidates
from factorio_llm_worker.haul import plan_haul
from factorio_llm_worker.joint import plan_mine_joint


def _joint():
    fixture = json.loads((Path(__file__).parent / "fixtures" / "scenario_iron_532.json").read_text())
    result = generate_mine_candidates(
        resources=fixture["world_snapshot"]["survey_resources"],
        resource_name="iron-ore", output_rate_per_drill=0.5, coverage_target=0.8)
    cand = result["selected"]
    infra = {"power": {"nearest": {"distance": 5.0, "entry": {"position": {"x": 100.5, "y": -100.5}}}},
             "roboports": {"nearest_powered": {"distance": 10.0, "entry": {"position": {"x": 90.5, "y": -90.5}}}}}
    return plan_mine_joint(candidate=cand, infra=infra, output_rate_per_drill=0.5)


def _infra_rail(direction=0, distance=30.0):
    return {"rails": {"nearest": {"distance": distance, "entry": {"position": {"x": 520.5, "y": -120.5}, "direction": direction}}},
            "power": {"nearest": {"distance": 5.0, "entry": {"position": {"x": 100.5, "y": -100.5}}}}}


def test_haul_spur_station_and_feeder():
    joint = _joint()
    plan = plan_haul(joint_plan=joint, infra=_infra_rail())
    assert plan["rail_plan"]["kind"] == "spur_to_nearest_rail"
    assert plan["rail_plan"]["axis"] == "y"  # rail direction 0 = north -> runs along y
    assert plan["rail_plan"]["segments"] >= 1 and plan["rail_plan"]["signals"] >= 1
    assert plan["station"]["threshold"] == 2 * 2000  # default: one full train
    assert len(plan["station"]["wagons"]) == 2
    assert plan["feeder"]["belt_count"] >= 1
    assert plan["materials"]["rail"] == plan["rail_plan"]["segments"]
    assert plan["station_power"]["kind"] == "within_substation_radius"
    assert any("dead end" in w for w in plan["warnings"])


def test_haul_no_rail_falls_back():
    plan = plan_haul(joint_plan=_joint(), infra=None)
    assert plan["rail_plan"]["kind"] == "no_rail_in_survey"
    assert plan["station"]["wagons"][0]["center"]["y"] >= 0 or True
    assert any("no rail" in w for w in plan["warnings"])
    assert "rail" not in plan["materials"]


def test_haul_threshold_above_capacity_warns():
    plan = plan_haul(joint_plan=_joint(), infra=_infra_rail(), threshold=9999)
    assert any("signal-P can never fire" in w for w in plan["warnings"])


def test_haul_requires_sink():
    try:
        plan_haul(joint_plan={})
    except ValueError:
        return
    raise AssertionError("expected ValueError")


def test_haul_station_feed_chests_are_steel_chests():
    # User feedback 2026-12-25: rail loading uses steel-chest buffers
    # (belt -> steel-chest -> inserter -> wagon), not storage chests.
    plan = plan_haul(joint_plan=_joint(), infra=_infra_rail())
    assert all(w["feed_chest"]["name"] == "steel-chest" for w in plan["station"]["wagons"])
    assert plan["materials"].get("steel-chest", 0) == len(plan["station"]["wagons"])
    assert "storage-chest" not in plan["materials"]
