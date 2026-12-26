"""Lua handler tests for scripts/handlers/rails.lua with a fake surface."""

from pathlib import Path

import pytest
from lupa import LuaRuntime

ROOT = Path(__file__).resolve().parents[1]
MOD = ROOT / "mod" / "factorio-llm-worker"
FAKE = ROOT / "tests" / "fixtures" / "fake_rails.lua"


@pytest.fixture(scope="module")
def lua():
    runtime = LuaRuntime()
    runtime.globals().MOD_PATH = str(MOD)
    runtime.execute("package.path = MOD_PATH .. '/?.lua;' .. package.path")
    runtime.execute(FAKE.read_text())
    return runtime


def run(lua, body: str) -> None:
    lua.execute("local rails = rails created = {} " + body + " return true")


def test_dry_run_lists_candidates_without_placing(lua):
    run(lua,
        "local r = rails.rail_extend_greedy({surface='nauvis', from={position={x=453, y=75}}, dry_run=true}) "
        "assert(r.status == 'preview' and r.end_index == 0 and #r.candidates == 3) "
        "assert(r.candidates[1].name == 'straight-rail' and r.candidates[1].position.y == 73) "
        "assert(#created == 0)")


def test_apply_places_first_free_candidate(lua):
    run(lua,
        "local r = rails.rail_extend_greedy({surface='nauvis', from={position={x=453, y=75}}, dry_run=false}) "
        "assert(r.status == 'placed' and r.verified) "
        "assert(r.chosen.name == 'straight-rail' and r.placed_position.y == 73) "
        "assert(#created == 1)")


def test_apply_choose_index_picks_curve(lua):
    run(lua,
        "local r = rails.rail_extend_greedy({surface='nauvis', from={position={x=453, y=75}}, dry_run=false, choose=3}) "
        "assert(r.status == 'placed' and r.chosen.name == 'curved-rail-a' and r.chosen.direction == 2) "
        "assert(#created == 1)")


def test_missing_rail_errors(lua):
    with pytest.raises(Exception):
        run(lua, "rails.rail_extend_greedy({surface='nauvis', from={position={x=1, y=1}}, dry_run=true})")
