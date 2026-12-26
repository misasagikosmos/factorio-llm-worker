"""Lua handler tests for scripts/handlers/perception.lua with a fake game."""

from pathlib import Path

import pytest
from lupa import LuaRuntime

ROOT = Path(__file__).resolve().parents[1]
MOD = ROOT / "mod" / "factorio-llm-worker"


@pytest.fixture(scope="module")
def lua():
    runtime = LuaRuntime()
    runtime.globals().MOD_PATH = str(MOD)
    runtime.execute("package.path = MOD_PATH .. '/?.lua;' .. package.path")
    runtime.execute((ROOT / "tests" / "fixtures" / "fake_game.lua").read_text())
    return runtime


def run(lua, body: str) -> None:
    lua.execute("local perception = perception " + body + " return true")


def test_survey_terrain_counts_and_obstacles(lua):
    run(lua,
        "local r = perception.survey_terrain({surface='nauvis', area={left_top={x=0,y=0}, right_bottom={x=50,y=50}}}) "
        "assert(r.meta.tick == 123 and r.meta.surface == 'nauvis') "
        "assert(r.tiles.water == 1 and r.tiles.cliff == 1) "
        "assert(#r.obstacles == 1 and r.obstacles[1].name == 'tree') "
        "local found = false for _, c in ipairs(r.census) do if c.name == 'iron-ore' and c.count == 2 then found = true end end "
        "assert(found)")


def test_survey_resources_aggregates_amount(lua):
    run(lua,
        "local r = perception.survey_resources({surface='nauvis', area={left_top={x=0,y=0}, right_bottom={x=50,y=50}}}) "
        "local g = r.resources[1] "
        "assert(g.name == 'iron-ore' and g.tiles == 2 and g.total_amount == 1500) "
        "assert(g.bbox.left_top.x == 10 and g.bbox.right_bottom.x == 11)")


def test_survey_infra_rails_power_roboports_logistics(lua):
    run(lua,
        "local r = perception.survey_infra({surface='nauvis', area={left_top={x=0,y=0}, right_bottom={x=50,y=50}}, near={x=0,y=0}, items={'iron-plate'}}) "
        "assert(r.rails.count == 1) "
        "assert(#r.power.network_ids == 1 and r.power.network_ids[1] == 1) "
        "assert(#r.roboports.list == 2) "
        "assert(r.roboports.nearest_powered.entry.position.x == 40) "
        "assert(r.logistics.networks[1].network_id == 7) "
        "assert(r.logistics.networks[1].item_counts['iron-plate'] == 42) "
        "assert(r.logistics.nearest_network.network_id == 7)")


def test_describe_prototype_from_global(lua):
    run(lua,
        "local r = perception.describe_prototype({name='electric-mining-drill'}) "
        "assert(r.source == 'prototypes.entity') "
        "assert(r.facts.mining_speed == 1 and r.facts.energy_usage == 0.09) "
        "assert(r.facts.selection_box.left_top.x == -1.5 and r.facts.selection_box.right_bottom.x == 1.5) "
        "assert(r.facts.collision_box.left_top.x == -1.34 and r.facts.collision_box.right_bottom.x == 1.34)")


def test_describe_prototype_returns_radii_and_belt_max_distance(lua):
    run(lua,
        "local r = perception.describe_prototype({name='roboport'}) "
        "assert(r.facts.construction_radius == 55 and r.facts.logistic_radius == 55) "
        "assert(r.facts.selection_box.right_bottom.x == 2) "
        "local b = perception.describe_prototype({name='express-transport-belt'}) "
        "assert(b.facts.max_distance == 9)")


def test_describe_prototype_missing_errors(lua):
    with pytest.raises(Exception):
        lua.execute("perception.describe_prototype({name='no-such-thing'})")


def test_survey_resource_chunk_charted_returns_tiled_points(lua):
    run(lua,
        "local r = perception.survey_resource_chunk({surface='nauvis', area={left_top={x=0,y=0}, right_bottom={x=32,y=32}}, resource_name='iron-ore', chunk_size=32}) "
        "assert(r.visibility.status == 'COMPLETE') "
        "assert(#r.visibility.observed_chunks == 1 and r.visibility.observed_chunks[1].x == 0) "
        "assert(#r.points == 2 and r.points[1].tile.x == 10 and r.points[1].tile.y == 10) "
        "assert(r.aggregates[1].name == 'iron-ore' and r.aggregates[1].tiles == 2)")


def test_survey_resource_chunk_uncharted_never_leaks_points(lua):
    run(lua,
        "local r = perception.survey_resource_chunk({surface='nauvis', area={left_top={x=3168,y=3168}, right_bottom={x=3200,y=3200}}, chunk_size=32}) "
        "assert(r.visibility.status == 'PARTIAL') "
        "assert(#r.visibility.observed_chunks == 0 and #r.visibility.uncharted_chunks == 1) "
        "assert(#r.points == 0)")


def test_inspect_build_classifies_drills_belts_poles_ghosts(lua):
    run(lua,
        "local r = perception.inspect_build({surface='nauvis', area={left_top={x=0,y=0}, right_bottom={x=50,y=50}}}) "
        "assert(r.counts.drills == 1 and r.drills[1].status == 1 and r.drills[1].electric_network_id == 1) "
        "assert(r.counts.belts == 1 and r.counts.poles == 2) "
        "assert(r.counts.ghosts == 1 and r.ghosts[1].ghost_name == 'electric-mining-drill') "
        "assert(r.counts.roboports == 2)")
