"""Pure-function tests for tools/planning.py (plan_mine / plan_station)."""

import pytest

from factorio_llm_worker.tools.planning import plan_mine, plan_station
from mcp.server.mcpserver.exceptions import ToolError


def iron_survey():
    return {
        "meta": {"truncated": False},
        "resources": [
            {
                "name": "iron-ore", "tiles": 100, "total_amount": 25_089_151,
                "min_amount": 1000, "max_amount": 9000,
                "bbox": {"left_top": {"x": 509.5, "y": -106.5}, "right_bottom": {"x": 579.5, "y": 421.5}},
            },
            {"name": "coal", "tiles": 5, "total_amount": 1000, "min_amount": 100, "max_amount": 300,
             "bbox": {"left_top": {"x": 0, "y": 0}, "right_bottom": {"x": 4, "y": 4}}},
        ],
    }


def infra_near():
    return {
        "power": {"count": 10, "nearest": {"entry": {"name": "substation", "position": {"x": 550, "y": -20}}, "distance": 8.7}},
        "roboports": {"list": [], "nearest_powered": {"entry": {"name": "roboport", "position": {"x": 550, "y": -20}}, "distance": 12.0}},
        "rails": {"count": 1025, "nearest": {"entry": {"name": "straight-rail", "position": {"x": 500, "y": 0}}, "distance": 33.0}},
    }


def test_plan_mine_picks_largest_resource_and_fills_long_edges():
    plan = plan_mine(resources=iron_survey(), infra=infra_near())
    assert plan["dry_run"] is True
    assert plan["resource"]["name"] == "iron-ore"
    assert plan["resource"]["avg_amount_per_tile"] == pytest.approx(250891.51)
    # bbox is tall (528 tall vs 70 wide) -> west/east rows, facing inward (east=4, west=12, 16-step)
    directions = {d["direction"] for d in plan["drills"]}
    assert directions == {4, 12}
    assert len(plan["drills"]) == len(plan["output_tiles"]) > 0
    assert plan["trunks"]["long_axis"] == "y"
    assert plan["trunks"]["count"] == 2
    assert plan["materials"]["electric-mining-drill"] == len(plan["drills"])
    assert plan["power_plan"]["kind"] == "substation_radiation"  # 8.7 <= 10
    assert plan["logistics_plan"]["kind"] == "covered"  # 12 <= 45
    assert plan["rails_plan"]["kind"] == "extend"


def test_plan_mine_wide_bbox_uses_north_south_rows():
    survey = {"resources": [{"name": "copper-ore", "tiles": 10, "total_amount": 100, "min_amount": 1, "max_amount": 9,
                             "bbox": {"left_top": {"x": 0, "y": 0}, "right_bottom": {"x": 20, "y": 5}}}]}
    plan = plan_mine(resources=survey)
    assert {d["direction"] for d in plan["drills"]} == {8, 0}
    assert plan["trunks"]["long_axis"] == "x"


def test_plan_mine_throughput_bottleneck_warning():
    plan = plan_mine(resources=iron_survey(), output_rate_per_drill=0.5, belt_throughput=45.0)
    assert plan["throughput"]["estimated"] is True
    assert plan["throughput"]["total"] == len(plan["drills"]) * 0.5
    assert any("bottleneck" in w for w in plan["warnings"])
    # Two single-sided trunk lines carry one belt's worth in total.
    assert plan["throughput"]["lane_capacity"] == 22.5
    assert plan["throughput"]["single_trunk_capacity"] == 22.5
    assert plan["throughput"]["dual_trunk_capacity"] == 45.0


def test_plan_mine_no_rate_no_estimate():
    plan = plan_mine(resources=iron_survey())
    assert plan["throughput"]["estimated"] is False
    assert any("not estimated" in w for w in plan["warnings"])


def test_plan_mine_frog_hop_and_pole_chain():
    infra = {
        "power": {"nearest": {"distance": 40.0}},
        "roboports": {"nearest_powered": {"distance": 100.0}},
        "rails": {"nearest": {"distance": 5.0}},
    }
    plan = plan_mine(resources=iron_survey(), infra=infra, pole_spacing=9.0, construction_radius=45.0)
    assert plan["power_plan"]["kind"] == "pole_chain"
    assert plan["power_plan"]["poles_estimate"] == 5  # ceil(40/9)
    assert plan["logistics_plan"]["kind"] == "frog_hop"
    assert plan["logistics_plan"]["roboports_to_bridge"] == 3  # ceil(100/45)
    assert plan["materials"]["roboport"] == 3


def test_plan_mine_missing_infra_warns_and_shortfall():
    plan = plan_mine(resources=iron_survey(), inventory={"electric-mining-drill": 1})
    assert any("no infra survey" in w for w in plan["warnings"])
    assert plan["shortfalls"]["electric-mining-drill"] == len(plan["drills"]) - 1
    assert any("shortfall" in w for w in plan["warnings"])


def test_plan_mine_resource_name_and_errors():
    plan = plan_mine(resources=iron_survey(), resource_name="coal")
    assert plan["resource"]["name"] == "coal"
    with pytest.raises(ToolError):
        plan_mine(resources=iron_survey(), resource_name="uranium-ore")
    with pytest.raises(ToolError):
        plan_mine(resources={"resources": []})


def test_plan_station_wagon_coverage_and_formula():
    plan = plan_station(threshold=960, wagon_count=2, wagon_capacity=2000, station_position={"x": 100, "y": 50})
    assert plan["dry_run"] is True
    assert len(plan["wagons"]) == 2
    assert plan["wagons"][0]["center"]["x"] == 98  # loco_offset -2
    assert plan["wagons"][1]["center"]["x"] == 105  # +spacing 7
    assert plan["capacity"]["total"] == 4000
    assert plan["capacity"]["wagons_for_threshold"] == 1
    assert "P = floor((ore + 1) / threshold)" in plan["priority_formula"]
    assert plan["signal_chain"][1]["constant"] == 1  # C2: ore + 1 -> signal-0
    assert plan["signal_chain"][2]["constant"] == 960  # C1: / threshold -> signal-P
    assert plan["signal_chain"][3]["set_priority"] is True
    assert plan["materials"]["bulk-inserter"] == 2


def test_plan_station_threshold_exceeds_capacity_warns():
    plan = plan_station(threshold=5000, wagon_count=2, wagon_capacity=2000)
    assert plan["capacity"]["wagons_for_threshold"] == 3
    assert any("can never fire" in w for w in plan["warnings"])


def test_plan_station_invalid_threshold():
    with pytest.raises(ToolError):
        plan_station(threshold=0)
    with pytest.raises(ToolError):
        plan_station(threshold=-1)


def test_plan_station_default_chest_is_steel_chest():
    from factorio_llm_worker.tools.planning import plan_station
    plan = plan_station(threshold=2000, wagon_count=2)
    assert all(w["feed_chest"]["name"] == "steel-chest" for w in plan["wagons"])
    assert plan["materials"]["steel-chest"] == 2
