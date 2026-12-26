"""Lua handler tests for scripts/handlers/placement.lua with a fake surface."""

from pathlib import Path

import pytest
from lupa import LuaRuntime

ROOT = Path(__file__).resolve().parents[1]
MOD = ROOT / "mod" / "factorio-llm-worker"
FAKE = ROOT / "tests" / "fixtures" / "fake_placement.lua"


@pytest.fixture(scope="module")
def lua():
    runtime = LuaRuntime()
    runtime.globals().MOD_PATH = str(MOD)
    runtime.execute("package.path = MOD_PATH .. '/?.lua;' .. package.path")
    runtime.execute(FAKE.read_text())
    return runtime


def run(lua, body: str) -> None:
    lua.execute("local placement = placement created = {} " + body + " return true")


def test_dry_run_does_not_create(lua):
    run(lua,
        "local r = placement.place_ghost_checked({surface='nauvis', dry_run=true, item={name='big-electric-pole', position={x=1, y=1}}}) "
        "assert(r.status == 'preview' and r.can_place and not r.verified) "
        "assert(#created == 0)")


def test_blocked_position(lua):
    run(lua,
        "local r = placement.place_ghost_checked({surface='nauvis', dry_run=false, item={name='big-electric-pole', position={x=999, y=1}}}) "
        "assert(r.status == 'blocked' and not r.can_place) "
        "assert(#created == 0)")


def test_existing_ghost_is_idempotent(lua):
    run(lua,
        "local r = placement.place_ghost_checked({surface='nauvis', dry_run=false, item={name='electric-mining-drill', position={x=10, y=10}}}) "
        "assert(r.status == 'exists' and r.existing_kind == 'ghost' and r.verified) "
        "assert(#created == 0)")


def test_place_verifies_readback(lua):
    run(lua,
        "local r = placement.place_ghost_checked({surface='nauvis', dry_run=false, item={name='express-transport-belt', position={x=2, y=2}, direction=4}}) "
        "assert(r.status == 'placed' and r.verified and not r.drift) "
        "assert(r.placed_position.x == 2.5 and r.placed_position.y == 2.5 and r.placed_direction == 4) "
        "assert(#created == 1)")


def test_existing_ghost_half_tile_offset_is_idempotent(lua):
    # Ghost reported at requested + 0.5 (pitfall P) must still be 'exists'.
    run(lua,
        "local r = placement.place_ghost_checked({surface='nauvis', dry_run=false, item={name='express-transport-belt', position={x=20, y=20}, direction=4}}) "
        "assert(r.status == 'exists' and r.existing_kind == 'ghost' and r.verified) "
        "assert(#created == 0)")


def test_direction_mismatch_is_not_existing(lua):
    # Same tile, different direction: not idempotent, must attempt placement.
    run(lua,
        "local r = placement.place_ghost_checked({surface='nauvis', dry_run=false, item={name='express-transport-belt', position={x=20, y=20}, direction=0}}) "
        "assert(r.status == 'placed' and r.verified) "
        "assert(#created == 1)")


def test_neighbor_tile_ghost_is_not_existing(lua):
    # A ghost at (20.5, 20.5) belongs to tile (20, 20), not (21, 20).
    run(lua,
        "local r = placement.place_ghost_checked({surface='nauvis', dry_run=false, item={name='express-transport-belt', position={x=21, y=20}, direction=4}}) "
        "assert(r.status == 'placed' and r.verified) "
        "assert(#created == 1)")


def test_build_plan_counts_materials(lua):
    run(lua,
        "local r = placement.build_plan_ghosts({surface='nauvis', dry_run=true, items={{name='big-electric-pole', position={x=1, y=1}}, {name='big-electric-pole', position={x=3, y=3}}, {name='roboport', position={x=999, y=9}}}}) "
        "assert(r.summary.preview == 2 and r.summary.blocked == 1) "
        "assert(r.materials['big-electric-pole'] == 2 and r.materials.roboport == nil)")



def test_existing_ghost_wins_over_blocked_can_place(lua):
    # A ghost already sits at x=999 where can_place is false: replay must say exists.
    run(lua,
        "local r = placement.place_ghost_checked({surface='nauvis', dry_run=false, item={name='big-electric-pole', position={x=999, y=5}}}) "
        "assert(r.status == 'exists' and r.verified) "
        "assert(#created == 0)")


def test_preview_reports_exists_on_occupied_tile(lua):
    # Preview/apply semantics must agree (advisor P1): a tile already holding
    # a matching ghost is 'exists' in dry_run too, not 'blocked'.
    run(lua,
        "local r = placement.place_ghost_checked({surface='nauvis', dry_run=true, item={name='big-electric-pole', position={x=999, y=5}}}) "
        "assert(r.status == 'exists' and r.existing_kind == 'ghost' and r.verified) "
        "assert(#created == 0)")


def test_preview_exists_wins_over_can_place(lua):
    # A matching ghost at (20,20) exists; preview must report 'exists' (not
    # 'preview') even though the fixture's can_place would allow the tile.
    run(lua,
        "local r = placement.place_ghost_checked({surface='nauvis', dry_run=true, item={name='express-transport-belt', position={x=20, y=20}, direction=4}}) "
        "assert(r.status == 'exists' and r.existing_kind == 'ghost' and r.verified) "
        "assert(#created == 0)")


def test_multitile_footprint_counts_as_exists(lua):
    # A built 3x3 roboport at center (544,-89) covers plan item (543.5,-89.5):
    # floor-tile equality misses it. Footprint-only matches count as exists
    # ONLY when can_place is false (genuine occupancy); verified stays false
    # because the identity is weaker (round-2 advisor).
    run(lua,
        "local r = placement.place_ghost_checked({surface='nauvis', dry_run=true, item={name='roboport', position={x=543.5, y=-89.5}, direction=0}}) "
        "assert(r.status == 'exists' and r.existing_kind == 'entity' and r.existing_match == 'footprint') "
        "assert(not r.verified) "
        "assert(#created == 0)")


def test_footprint_without_occupancy_is_preview(lua):
    # Footprint covering the point but placement still allowed => NOT exists;
    # falls through to normal preview so a real verdict is not masked.
    run(lua,
        "local r = placement.place_ghost_checked({surface='nauvis', dry_run=true, item={name='roboport', position={x=560, y=-89.5}, direction=0}}) "
        "assert(r.status == 'preview') "
        "assert(#created == 0)")


def test_intra_batch_conflict_is_rejected(lua):
    # Two items claiming the same tile: can_place alone cannot see the first
    # claim, so the batch must reject the second (round-2 advisor P1).
    run(lua,
        "local r = placement.build_plan_ghosts({surface='nauvis', dry_run=false, items={ "
        "{name='big-electric-pole', position={x=50, y=50}}, {name='big-electric-pole', position={x=50, y=50}} }}) "
        "assert(r.summary.placed == 1 and r.summary.failed == 1, 'got p=' .. r.summary.placed .. ' f=' .. r.summary.failed) "
        "assert(#created == 1)")


def test_unmatched_typed_end_is_rejected(lua):
    # An input end with no output 2 tiles ahead must fail BEFORE mutating.
    run(lua,
        "local r = placement.build_plan_ghosts({surface='nauvis', dry_run=false, items={ "
        "{name='express-underground-belt', position={x=60, y=60}, direction=0, type='input'} }}) "
        "assert(r.summary.failed == 1 and r.summary.placed == 0) "
        "assert(#created == 0)")


def test_pair_output_first_ordering(lua):
    # Output listed BEFORE input must still pair (no input-first assumption).
    run(lua,
        "local r = placement.build_plan_ghosts({surface='nauvis', dry_run=false, items={ "
        "{name='express-underground-belt', position={x=70, y=68}, direction=0, type='output'}, "
        "{name='express-underground-belt', position={x=70, y=70}, direction=0, type='input'} }}) "
        "assert(r.summary.placed == 2 and r.summary.failed == 0, 'got p=' .. r.summary.placed .. ' f=' .. r.summary.failed) "
        "assert(#created == 2)")


def test_typed_end_wrong_type_not_exists(lua):
    # A typed item must not report 'exists' against an end with the OPPOSITE
    # belt_to_ground_type (would mask a mis-typed ghost).
    run(lua,
        "local r = placement.place_ghost_checked({surface='nauvis', dry_run=true, item={name='express-underground-belt', position={x=40, y=40}, direction=0, type='output'}}) "
        "assert(r.status ~= 'exists') "
        "assert(#created == 0)")


def test_pair_with_built_mate_reports_exists(lua):
    # Bots built the UGB pair between runs: replaying the pair must report
    # exists/exists with a valid neighbour readback, NOT 'pair rollback'.
    run(lua,
        "local r = placement.build_plan_ghosts({surface='nauvis', dry_run=false, items={ "
        "{name='express-underground-belt', position={x=40, y=40}, direction=0, type='input'}, "
        "{name='express-underground-belt', position={x=40, y=38}, direction=0, type='output'} }}) "
        "assert(r.summary.exists == 2 and r.summary.failed == 0, 'got ' .. r.summary.exists .. '/' .. r.summary.failed) "
        "assert(#created == 0)")


def test_preview_plan_counts_exists_separately(lua):
    run(lua,
        "local r = placement.build_plan_ghosts({surface='nauvis', dry_run=true, items={{name='big-electric-pole', position={x=999, y=5}}, {name='big-electric-pole', position={x=1, y=1}}, {name='roboport', position={x=999, y=9}}}}) "
        "assert(r.summary.exists == 1 and r.summary.preview == 1 and r.summary.blocked == 1) "
        "assert(r.materials['big-electric-pole'] == 1)")
