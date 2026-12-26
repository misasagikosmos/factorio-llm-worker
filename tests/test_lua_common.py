"""Lua unit tests for scripts/common.lua, executed inside lupa."""

from pathlib import Path

import pytest
from lupa import LuaRuntime

COMMON = Path(__file__).resolve().parents[1] / "mod" / "factorio-llm-worker" / "scripts" / "common.lua"


@pytest.fixture(scope="module")
def lua():
    runtime = LuaRuntime()
    runtime.globals().COMMON_PATH = str(COMMON)
    return runtime


def run(lua, body: str) -> None:
    lua.execute(
        "local common = dofile(COMMON_PATH) " + body + " return true"
    )


def test_distance(lua):
    run(lua, "assert(common.distance(0, 0, 3, 4) == 5) "
        "assert(common.pos_distance({x=0, y=0}, {x=0, y=2}) == 2)")


def test_normalize_area_swaps_corners(lua):
    run(lua,
        "local a = common.normalize_area({left_top={x=10, y=20}, right_bottom={x=2, y=5}}) "
        "assert(a.left_top.x == 2 and a.left_top.y == 5) "
        "assert(a.right_bottom.x == 10 and a.right_bottom.y == 20) "
        "assert(a.width == 8 and a.height == 15) "
        "local bad, err = common.normalize_area({left_top={x=1}}) "
        "assert(bad == nil and err ~= nil)")


def test_bbox_of(lua):
    run(lua,
        "local b = common.bbox_of({{x=3, y=9}, {x=-1, y=4}}) "
        "assert(b.left_top.x == -1 and b.right_bottom.y == 9) "
        "assert(common.bbox_of({}) == nil)")


def test_can_place_ok_requires_both(lua):
    run(lua,
        "assert(common.can_place_ok(true, true)) "
        "assert(not common.can_place_ok(true, false)) "
        "assert(not common.can_place_ok(false, true))")


def test_safe_catches_errors(lua):
    run(lua,
        "local ok, v = common.safe(function() return 42 end) "
        "assert(ok and v == 42) "
        "local ok2, err = common.safe(function() error('boom') end) "
        "assert(not ok2 and err ~= nil)")


def test_filter_by_names_array_and_set(lua):
    run(lua,
        "local ents = {{name='tree'}, {name='stone'}, {name='tree'}} "
        "assert(#common.filter_by_names(ents, {'tree'}) == 2) "
        "assert(#common.filter_by_names(ents, {stone=true}) == 1)")


def test_sanitize_drops_functions(lua):
    run(lua,
        "local c = common.sanitize({a=1, fn=function() end, list={1, 2}}) "
        "assert(c.a == 1 and c.fn == nil and c.list[2] == 2)")


def test_tile_chunk_and_half_open_bbox(lua):
    run(lua,
        "assert(common.tile_of(-0.5, -1.5) == -1 and select(2, common.tile_of(-0.5, -1.5)) == -2) "
        "local cx, cy = common.chunk_of(-1, -1, 32) assert(cx == -1 and cy == -1) "
        "local b = common.tile_bbox_of({{x=509.5, y=-106.5}, {x=553.5, y=-65.5}}) "
        "assert(b.x_min == 509 and b.y_min == -107 and b.x_max == 554 and b.y_max == -65) "
        "assert(common.is_chunk_charted(nil, nil, 0, 0) == nil) "
        "local chunks = common.chunks_overlapping({left_top={x=31,y=31}, right_bottom={x=33,y=33}}, 32) "
        "assert(#chunks == 4)")

