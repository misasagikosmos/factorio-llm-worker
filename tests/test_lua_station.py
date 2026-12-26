"""Lua handler tests for scripts/handlers/station.lua with fake entities."""

from pathlib import Path

import pytest
from lupa import LuaRuntime

ROOT = Path(__file__).resolve().parents[1]
MOD = ROOT / "mod" / "factorio-llm-worker"
FAKE = ROOT / "tests" / "fixtures" / "fake_station.lua"


@pytest.fixture(scope="module")
def lua():
    runtime = LuaRuntime()
    runtime.globals().MOD_PATH = str(MOD)
    runtime.execute("package.path = MOD_PATH .. '/?.lua;' .. package.path")
    runtime.execute(FAKE.read_text())
    return runtime


def run(lua, body: str) -> None:
    lua.execute("local station = station " + body + " return true")


def chain_params(extra=""):
    return (
        "{surface='nauvis', c2_position={x=10.5, y=10.5}, c1_position={x=11.5, y=10.5}, "
        "stop_position={x=20, y=20}, ore='iron-ore', threshold=960, chests={{position={x=9.5, y=10.5}}}, " + extra + "}"
    )


def test_configure_dry_run_writes_nothing(lua):
    run(lua, f"local r = station.configure_station_chain({chain_params('dry_run=true')}) "
             "assert(r.status == 'preview' and r.intended.c1.second_constant == 960)")


def test_configure_apply_writes_whole_table_and_wires(lua):
    run(lua, f"local r = station.configure_station_chain({chain_params('dry_run=false')}) "
             "assert(r.status == 'configured' and r.verified) "
             "assert(r.readback.c2.operation == '+' and r.readback.c2.second_constant == 1) "
             "assert(r.readback.c1.operation == '/' and r.readback.c1.second_constant == 960) "
             "assert(r.readback.stop_set_priority == true) "
             "assert(#r.links == 3 and r.links[1].ok and r.links[2].ok and r.links[3].ok)")


def test_configure_rejects_bad_threshold(lua):
    with pytest.raises(Exception):
        run(lua, f"station.configure_station_chain({chain_params('threshold=0, dry_run=true')})")


def test_set_trains_limit_preview_then_apply(lua):
    run(lua, "local r = station.set_trains_limit({surface='nauvis', stop_position={x=20, y=20}, limit=2, dry_run=true}) "
             "assert(r.status == 'preview' and r.old_limit == 4294967295)")
    run(lua, "local r = station.set_trains_limit({surface='nauvis', stop_position={x=20, y=20}, limit=2, dry_run=false}) "
             "assert(r.status == 'set' and r.verified and r.new_limit == 2)")


def test_wire_connect_preview_then_apply(lua):
    run(lua, "local r = station.wire_connect({surface='nauvis', from={position={x=10, y=10}, connector_id=3}, to={position={x=11, y=10}, connector_id=1}, dry_run=true}) "
             "assert(r.status == 'preview')")
    run(lua, "local r = station.wire_connect({surface='nauvis', from={position={x=10, y=10}, connector_id=3}, to={position={x=11, y=10}, connector_id=1}, dry_run=false}) "
             "assert(r.status == 'connected' and r.verified)")


def test_inspect_signal_chain_formula_check(lua):
    run(lua, f"station.configure_station_chain({chain_params('dry_run=false')})")
    run(lua, "local r = station.inspect_signal_chain({surface='nauvis', c2_position={x=10.5, y=10.5}, c1_position={x=11.5, y=10.5}, stop_position={x=20, y=20}, ore='iron-ore', threshold=960, chests={{position={x=9.5, y=10.5}}}}) "
             "assert(r.c2.input[1].count == 19200 and r.c2.output[1].count == 19201) "
             "assert(r.c1.output[1].count == 20 and r.stop.signals[1].count == 20) "
             "assert(r.formula_check.expected_P == 20 and r.formula_check.actual_P == 20 and r.formula_check.ok)")


def test_set_constant_combinator_preview_then_apply(lua):
    run(lua, "local r = station.set_constant_combinator({surface='nauvis', position={x=12.5, y=10.5}, signals={{name='iron-ore', count=19200}}, dry_run=true}) "
             "assert(r.status == 'preview' and r.intended[1].count == 19200)")
    run(lua, "local r = station.set_constant_combinator({surface='nauvis', position={x=12.5, y=10.5}, signals={{name='iron-ore', count=19200}}, dry_run=false}) "
             "assert(r.status == 'set' and r.verified and r.readback[1].name == 'iron-ore' and r.readback[1].min == 19200 and r.readback[1].max == 19200)")
