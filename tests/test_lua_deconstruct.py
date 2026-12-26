"""Lua handler tests for scripts/handlers/deconstruct.lua with a fake surface."""

from pathlib import Path

import pytest
from lupa import LuaRuntime

ROOT = Path(__file__).resolve().parents[1]
MOD = ROOT / "mod" / "factorio-llm-worker"
FAKE = ROOT / "tests" / "fixtures" / "fake_deconstruct.lua"


@pytest.fixture(scope="module")
def lua():
    runtime = LuaRuntime()
    runtime.globals().MOD_PATH = str(MOD)
    runtime.execute("package.path = MOD_PATH .. '/?.lua;' .. package.path")
    runtime.execute(FAKE.read_text())
    return runtime


def run(lua, body: str):
    lua.execute("destroyed = {} " + body + " return true")


def test_dry_run_is_default(lua):
    run(lua, """
        local r = deconstruct.remove_items({surface='nauvis', items={
          {name='express-underground-belt', position={x=470, y=-150}}}})
        assert(r.dry_run == true and r.removed == 1 and r.skipped == 0)
        assert(#destroyed == 0)
    """)


def test_apply_removes_exact_tile_and_name(lua):
    run(lua, """
        local r = deconstruct.remove_items({surface='nauvis', dry_run=false, items={
          {name='express-underground-belt', position={x=470, y=-150}},
          {name='express-underground-belt', position={x=472, y=-150}},
          {name='express-underground-belt', position={x=474, y=-150}}}})
        -- 470 ghost UGB + 472 entity UGB removed; 474 is a plain belt (name mismatch) -> skipped
        assert(r.removed == 2 and r.skipped == 1, 'removed=' .. r.removed .. ' skipped=' .. r.skipped)
        assert(#destroyed == 2)
        assert(destroyed[1].position.x == 470.5 and destroyed[2].position.x == 472.5)
    """)


def test_area_sweep_by_names(lua):
    run(lua, """
        local r = deconstruct.remove_items({surface='nauvis', dry_run=false,
          area={left_top={x=468, y=-152}, right_bottom={x=478, y=-149}},
          names={'express-underground-belt'}})
        -- both UGB ghosts + the UGB entity; plain belt excluded
        assert(r.removed == 3, 'removed=' .. r.removed)
        assert(#destroyed == 3)
        assert(r.by_name['express-underground-belt'] == 3)
    """)


def test_missing_target_is_skipped(lua):
    run(lua, """
        local r = deconstruct.remove_items({surface='nauvis', dry_run=false, items={
          {name='express-underground-belt', position={x=900, y=-150}}}})
        assert(r.removed == 0 and r.skipped == 1)
        assert(#destroyed == 0)
    """)


def test_removal_cap_bounds(lua):
    items = "".join(
        "{name='express-underground-belt', position={x=%d, y=-150}}," % i for i in range(4001)
    )
    run(lua, """
        local ok, err = pcall(function()
          deconstruct.remove_items({surface='nauvis', items={ITEMS}})
        end)
        assert(not ok, 'cap should reject oversized request')
    """.replace("ITEMS", items))


def test_requires_explicit_target(lua):
    run(lua, """
        local ok, err = pcall(function()
          deconstruct.remove_items({surface='nauvis'})
        end)
        assert(not ok, 'blanket removal must be rejected')
    """)

