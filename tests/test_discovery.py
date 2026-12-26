"""P3 discovery orchestration tests with a stub chunk-scan bridge."""

import pytest

from factorio_llm_worker.discovery import discover_resource_patch, patch_to_survey_payload


class StubBridge:
    """Mimics Lua survey_resource_chunk over an in-memory tile world."""

    def __init__(self, world, uncharted=()):
        self.world = world  # {(x, y): (name, amount)}
        self.uncharted = set(uncharted)
        self.calls = []

    async def call(self, method, params=None):
        assert method == "survey_resource_chunk"
        self.calls.append(params)
        size = params.get("chunk_size", 32)
        lt, rb = params["area"]["left_top"], params["area"]["right_bottom"]
        cx, cy = int(lt["x"] // size), int(lt["y"] // size)
        chunk = {"x": cx, "y": cy}
        if (cx, cy) in self.uncharted:
            return {"visibility": {"status": "PARTIAL", "observed_chunks": [],
                                   "uncharted_chunks": [chunk], "unknown_chunks": []},
                    "points": [], "aggregates": []}
        points = []
        for (tx, ty), (name, amount) in sorted(self.world.items()):
            if lt["x"] <= tx < rb["x"] and lt["y"] <= ty < rb["y"] and (tx // size, ty // size) == (cx, cy):
                if params.get("resource_name") and name != params["resource_name"]:
                    continue
                points.append({"name": name, "position": {"x": tx + 0.5, "y": ty + 0.5},
                               "tile": {"x": tx, "y": ty}, "amount": amount})
        return {"visibility": {"status": "COMPLETE", "observed_chunks": [chunk],
                               "uncharted_chunks": [], "unknown_chunks": []},
                "points": points, "aggregates": []}


async def test_discover_complete_patch_with_halo():
    world = {(0, 0): ("iron-ore", 100), (1, 0): ("iron-ore", 200), (0, 1): ("iron-ore", 300)}
    patch = await discover_resource_patch(StubBridge(world), anchor={"x": 0.5, "y": 0.5}, resource_name="iron-ore", halo=2)
    assert patch["status"] == "COMPLETE"
    assert patch["tiles"] == 3 and patch["total_amount"] == 600
    assert patch["tile_bbox"] == {"x_min": 0, "y_min": 0, "x_max": 2, "y_max": 2}
    assert patch["build_region"] == {"x_min": -2, "y_min": -2, "x_max": 4, "y_max": 4}
    assert patch["evidence"]["boundary_closed"] is True
    assert patch["evidence"]["visibility"] == "COMPLETE"


async def test_discover_reports_satellite_inside_halo():
    world = {(0, 0): ("iron-ore", 100), (1, 0): ("iron-ore", 100), (5, 0): ("iron-ore", 50)}
    patch = await discover_resource_patch(StubBridge(world), anchor={"x": 0.5, "y": 0.5}, resource_name="iron-ore", halo=5)
    assert patch["status"] == "COMPLETE"
    assert patch["tiles"] == 2
    assert len(patch["nearby_components"]) == 1
    assert patch["nearby_components"][0]["tiles"] == 1
    assert patch["nearby_components"][0]["min_chebyshev_distance"] == 4


async def test_discover_budget_exhausted_at_chunk_edge():
    world = {(31, 0): ("iron-ore", 100)}
    patch = await discover_resource_patch(StubBridge(world), anchor={"x": 31.5, "y": 0.5}, resource_name="iron-ore", halo=5, max_chunks=1)
    assert patch["status"] == "BUDGET_EXHAUSTED"
    assert patch["evidence"]["boundary_closed"] is False


async def test_discover_uncharted_frontier_is_partial_visibility():
    world = {(31, 0): ("iron-ore", 100)}
    bridge = StubBridge(world, uncharted={(1, 0)})
    patch = await discover_resource_patch(bridge, anchor={"x": 31.5, "y": 0.5}, resource_name="iron-ore", halo=5, max_rounds=5)
    assert patch["status"] == "PARTIAL_VISIBILITY"
    assert (1, 0) in patch["uncharted_chunks"]
    assert patch["evidence"]["visibility"] == "PARTIAL"


async def test_discover_no_resource_found():
    patch = await discover_resource_patch(StubBridge({}), anchor={"x": 0.5, "y": 0.5}, resource_name="iron-ore")
    assert patch["status"] == "NO_RESOURCE_FOUND"


async def test_discover_invalid_anchor_raises():
    with pytest.raises(ValueError):
        await discover_resource_patch(StubBridge({}), anchor={})


async def test_patch_to_survey_payload_conversion():
    world = {(0, 0): ("iron-ore", 100), (1, 0): ("iron-ore", 200)}
    patch = await discover_resource_patch(StubBridge(world), anchor={"x": 0.5, "y": 0.5}, resource_name="iron-ore", halo=2)
    payload = patch_to_survey_payload(patch)
    assert payload["meta"]["truncated"] is False
    resource = payload["resources"][0]
    assert resource["name"] == "iron-ore" and resource["tiles"] == 2
    assert resource["bbox"] == {"left_top": {"x": 0.5, "y": 0.5}, "right_bottom": {"x": 1.5, "y": 0.5}, "width": 2, "height": 1}
    assert resource["tile_bbox"] == patch["tile_bbox"]
    assert len(payload["list"]) == 2
