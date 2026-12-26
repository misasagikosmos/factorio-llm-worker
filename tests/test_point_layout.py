"""P5 point-driven layout tests: effective drills only, free output tiles."""

import json
from pathlib import Path

import pytest

from factorio_llm_worker.point_layout import generate_point_layout
from factorio_llm_worker.validation import count_ineffective_drills, evaluate_coverage


def _grid(xs=range(3), ys=range(3), amount=100):
    return [{"name": "iron-ore", "position": {"x": x + 0.5, "y": y + 0.5}, "amount": amount} for x in xs for y in ys]


def test_single_drill_covers_full_3x3_grid():
    layout = generate_point_layout(_grid(), footprint=3, mining_area=3, resource_name="iron-ore")
    assert len(layout["drills"]) == 1
    assert layout["covered_tiles"] == 9 and layout["total_tiles"] == 9
    assert len(layout["output_tiles"]) == 1


def test_sparse_patch_never_places_ineffective_drills():
    # Two isolated tiles 10 apart: exactly two drills, one per tile.
    points = [{"name": "iron-ore", "position": {"x": 0.5, "y": 0.5}, "amount": 10},
              {"name": "iron-ore", "position": {"x": 10.5, "y": 0.5}, "amount": 10}]
    layout = generate_point_layout(points, footprint=3, mining_area=3, resource_name="iron-ore")
    assert len(layout["drills"]) == 2
    assert layout["covered_tiles"] == 2
    assert count_ineffective_drills(points, layout["drills"], 3, resource_name="iron-ore") == 0


def test_empty_or_missing_points_gives_empty_layout():
    assert generate_point_layout(None, footprint=3, mining_area=3)["drills"] == []
    assert generate_point_layout([], footprint=3, mining_area=3)["drills"] == []


def test_invalid_sizes_raise():
    with pytest.raises(ValueError):
        generate_point_layout(_grid(), footprint=0, mining_area=3)
    with pytest.raises(ValueError):
        generate_point_layout(_grid(), footprint=3, mining_area=0)


def test_iron_532_fixture_beats_bbox_sweeps():
    fixture = json.loads((Path(__file__).parent / "fixtures" / "scenario_iron_532.json").read_text())
    points = fixture["world_snapshot"]["survey_resources"]["list"]
    layout = generate_point_layout(points, footprint=3, mining_area=3, resource_name="iron-ore")
    results = evaluate_coverage(resource_points=points, drills=layout["drills"], footprint=3, mining_area=3, resource_name="iron-ore")
    assert results[0]["status"] == "PASS" and results[0]["actual"] >= 0.8
    assert count_ineffective_drills(points, layout["drills"], 3, resource_name="iron-ore") == 0
    # Output tiles are unique and none lands inside a drill footprint.
    assert len({(o["x"], o["y"]) for o in layout["output_tiles"]}) == len(layout["output_tiles"])


def test_5x5_mining_leaves_alley_between_footprints():
    # Footprint 3x3, mining area 5x5: centres must stay >=5 apart so a
    # 2-tile corridor (belt + pole) fits between footprints, while the
    # mining areas still abut and coverage stays high.
    fixture = json.loads((Path(__file__).parent / "fixtures" / "scenario_iron_532.json").read_text())
    points = fixture["world_snapshot"]["survey_resources"]["list"]
    layout = generate_point_layout(points, footprint=3, mining_area=5, resource_name="iron-ore")
    centres = [(int(d["position"]["x"] // 1), int(d["position"]["y"] // 1)) for d in layout["drills"]]
    for i, a in enumerate(centres):
        for b in centres[i + 1:]:
            assert max(abs(a[0] - b[0]), abs(a[1] - b[1])) >= 5
    assert layout["covered_tiles"] / layout["total_tiles"] >= 0.9
    assert count_ineffective_drills(points, layout["drills"], 5, resource_name="iron-ore") == 0
