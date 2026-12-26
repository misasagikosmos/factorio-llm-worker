"""P0 independent validator tests + real-scenario replay (iron-532 fixture)."""

import json
from pathlib import Path

import pytest

from factorio_llm_worker.tools.planning import plan_mine
from factorio_llm_worker.validation import count_ineffective_drills, evaluate_coverage


def _grid(amount=100, xs=range(3), ys=range(3), name="iron-ore"):
    return [
        {"name": name, "position": {"x": x + 0.5, "y": y + 0.5}, "amount": amount}
        for x in xs for y in ys
    ]


def _drill(x, y):
    return {"name": "electric-mining-drill", "position": {"x": x + 0.5, "y": y + 0.5}, "direction": 8}


def test_full_coverage_passes():
    results = evaluate_coverage(resource_points=_grid(), drills=[_drill(1, 1)], footprint=3, resource_name="iron-ore")
    by_id = {r["rule_id"]: r for r in results}
    assert by_id["resource.coverage"]["status"] == "PASS"
    assert by_id["resource.coverage"]["actual"] == pytest.approx(1.0)
    assert by_id["resource.coverage"]["phase"] == "performance"
    assert by_id["resource.coverage"]["required"] == 0.8
    assert by_id["resource.weighted_coverage"]["actual"] == pytest.approx(1.0)


def test_corner_drill_fails_coverage():
    results = evaluate_coverage(resource_points=_grid(), drills=[_drill(0, 0)], footprint=3, resource_name="iron-ore")
    # drill at tile (0,0) covers tiles -1..1 in both axes -> only the 4 grid tiles x in {0,1}, y in {0,1}
    first = results[0]
    assert first["status"] == "FAIL"
    assert first["actual"] == pytest.approx(4 / 9)
    assert first["evidence"]["covered_tiles"] == 4
    assert first["evidence"]["total_tiles"] == 9


def test_weighted_coverage_differs_from_spatial():
    points = _grid(amount=1)
    for p in points:
        if p["position"]["x"] < 1.5:  # left column is rich
            p["amount"] = 1000
    results = evaluate_coverage(resource_points=points, drills=[_drill(0, 0)], footprint=3, resource_name="iron-ore")
    by_id = {r["rule_id"]: r for r in results}
    assert by_id["resource.coverage"]["actual"] == pytest.approx(4 / 9)
    # covered amounts: (0,0),(0,1),(1,0),(1,1) -> 1000+1000+1+1 = 2002; total = 3000+6=3006
    assert by_id["resource.weighted_coverage"]["actual"] == pytest.approx(2002 / 3006)
    assert by_id["resource.weighted_coverage"]["status"] == "FAIL"  # 0.666 < 0.8


def test_truncated_is_unknown_not_fail():
    results = evaluate_coverage(resource_points=_grid(), drills=[_drill(1, 1)], footprint=3, truncated=True)
    assert all(r["status"] == "UNKNOWN" and r["actual"] is None for r in results)


def test_missing_or_empty_points_is_unknown():
    for points in (None, []):
        results = evaluate_coverage(resource_points=points, drills=[_drill(1, 1)], footprint=3)
        assert all(r["status"] == "UNKNOWN" for r in results)


def test_duplicate_tiles_deduplicated():
    points = _grid()
    points.append({"name": "iron-ore", "position": {"x": 1.5, "y": 1.5}, "amount": 999})
    results = evaluate_coverage(resource_points=points, drills=[_drill(1, 1)], footprint=3, resource_name="iron-ore")
    assert results[0]["evidence"]["total_tiles"] == 9
    assert results[0]["actual"] == pytest.approx(1.0)


def test_other_resource_points_filtered():
    points = _grid() + _grid(xs=range(10, 13), ys=range(10, 13), name="coal")
    results = evaluate_coverage(resource_points=points, drills=[_drill(1, 1)], footprint=3, resource_name="iron-ore")
    assert results[0]["evidence"]["total_tiles"] == 9


def test_missing_amount_makes_weighted_unknown_only():
    points = _grid()
    del points[0]["amount"]
    results = evaluate_coverage(resource_points=points, drills=[_drill(1, 1)], footprint=3, resource_name="iron-ore")
    by_id = {r["rule_id"]: r for r in results}
    assert by_id["resource.coverage"]["status"] == "PASS"
    assert by_id["resource.weighted_coverage"]["status"] == "UNKNOWN"


def test_footprint_geometry_boundaries():
    # footprint 3 centred on tile 0 covers tiles -1, 0, 1 -- not 2 or -2
    points = [{"position": {"x": x + 0.5, "y": 0.5}, "amount": 10} for x in (-2, -1, 0, 1, 2)]
    results = evaluate_coverage(resource_points=points, drills=[_drill(0, 0)], footprint=3)
    assert results[0]["actual"] == pytest.approx(3 / 5)


def test_invalid_inputs_raise():
    with pytest.raises(ValueError):
        evaluate_coverage(resource_points=_grid(), drills=[], footprint=0)
    with pytest.raises(ValueError):
        evaluate_coverage(resource_points=_grid(), drills=[], footprint=3, coverage_target=1.5)


def test_mining_area_separate_from_footprint():
    # footprint 3, mining_area 5: a drill at (0,0) mines tiles -2..2, not -1..1.
    points = [{"position": {"x": x + 0.5, "y": 0.5}, "amount": 10} for x in (-2, -1, 0, 1, 2)]
    results = evaluate_coverage(resource_points=points, drills=[_drill(0, 0)], footprint=3, mining_area=5)
    assert results[0]["actual"] == pytest.approx(1.0)
    assert results[0]["evidence"]["mining_area"] == 5
    results = evaluate_coverage(resource_points=points, drills=[_drill(0, 0)], footprint=3, mining_area=3)
    assert results[0]["actual"] == pytest.approx(3 / 5)


def test_count_ineffective_drills():
    points = _grid(xs=range(3), ys=range(3))
    assert count_ineffective_drills(points, [_drill(1, 1)], 3, resource_name="iron-ore") == 0
    assert count_ineffective_drills(points, [_drill(10, 10)], 3, resource_name="iron-ore") == 1
    # mining_area 5 reaches from (4,0) to tiles x=2..3? No: -? centre 4 covers 2..6, grid max 2 -> effective via x=2.
    assert count_ineffective_drills(points, [_drill(4, 0)], 5, resource_name="iron-ore") == 0
    assert count_ineffective_drills(points, [_drill(5, 0)], 5, resource_name="iron-ore") == 1
    assert count_ineffective_drills(None, [_drill(1, 1)], 3) is None
    assert count_ineffective_drills([], [_drill(1, 1)], 3) is None


def test_scenario_replay_iron_532_flags_old_edge_fill_plan():
    fixture = json.loads((Path(__file__).parent / "fixtures" / "scenario_iron_532.json").read_text())
    snapshot = fixture["world_snapshot"]["survey_resources"]
    req = fixture["request"]
    plan = plan_mine(
        resources=snapshot,
        resource_name=req["resource_name"],
        drill_name=req["drill_name"],
        drill_footprint=req["drill_footprint"],
        belt_name=req["belt_name"],
        belt_throughput=req["belt_throughput"],
        output_rate_per_drill=req["output_rate_per_drill"],
        coverage_target=req["coverage_target"],
    )
    assert len(plan["drills"]) == 12
    by_id = {c["rule_id"]: c for c in plan["check_results"]}
    assert by_id["resource.coverage"]["status"] == "FAIL"
    assert by_id["resource.coverage"]["actual"] < req["coverage_target"]  # 5x5 mining: 0.511, still below the 0.8 target
    assert by_id["resource.coverage"]["evidence"]["total_tiles"] == 315
    assert by_id["resource.weighted_coverage"]["status"] == "FAIL"
    assert any("validation FAIL" in w for w in plan["warnings"])


def test_plan_mine_without_points_reports_unknown_coverage():
    plan = plan_mine(resources={"resources": [{"name": "iron-ore", "tiles": 10, "total_amount": 100,
                                                "bbox": {"left_top": {"x": 0, "y": 0}, "right_bottom": {"x": 10, "y": 10}}}]})
    by_id = {c["rule_id"]: c for c in plan["check_results"]}
    assert by_id["resource.coverage"]["status"] == "UNKNOWN"
