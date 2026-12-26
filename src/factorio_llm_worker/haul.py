"""P8 factory/rail joint planning: mine sink -> rail spur -> loading station.

Pure and dry_run. Takes a P6 joint plan (its transport sink is the haul
origin) plus an infra survey (nearest rail / power), and produces:
  - a rail spur estimate from the sink to the nearest rail entry
    (geometry is executed later by rail_extend_chain; this module only
    counts segments/signals and derives the station axis),
  - a loading-station spec via plan_station (wagon layout + signal chain),
  - an L-shaped feeder belt run from the sink chest to the first feed chest,
  - merged materials, power note for the station, and verification checks.

Numeric inputs resolve explicit > fact > assumed (recorded in assumptions).
"""

from __future__ import annotations

import math
from typing import Any

from mcp.server.mcpserver.exceptions import ToolError

from .tools.planning import _ceil_div, _pos, _resolve_param, plan_station


def _tile(pos: dict[str, Any]) -> tuple[int, int]:
    return (math.floor(pos["x"]), math.floor(pos["y"]))


def _feeder_tiles(start: dict[str, float], end: dict[str, float]) -> list[dict[str, float]]:
    """L-shaped belt tiles from start (exclusive) to end (inclusive): x-run then y-run."""
    sx, sy = _tile(start)
    ex, ey = _tile(end)
    tiles: list[tuple[int, int]] = []
    x, y = sx, sy
    while x != ex:
        x += 1 if ex > x else -1
        tiles.append((x, y))
    while y != ey:
        y += 1 if ey > y else -1
        tiles.append((x, y))
    return [_pos(tx + 0.5, ty + 0.5) for tx, ty in tiles]


def plan_haul(
    *,
    joint_plan: dict[str, Any],
    infra: dict[str, Any] | None = None,
    threshold: int | None = None,
    wagon_count: int = 2,
    wagon_capacity: int | None = None,
    wagon_spacing: float | None = None,
    rail_segment_length: float | None = None,
    signal_spacing: float | None = None,
    substation_radius: float | None = None,
    belt_name: str = "express-transport-belt",
    chest_name: str = "steel-chest",
    facts: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Plan rail spur + loading station for a joint mine plan's sink."""
    transport = joint_plan.get("transport_plan") or {}
    sink = transport.get("sink") or {}
    if not sink.get("position") or not sink.get("chest_position"):
        raise ValueError("joint_plan.transport_plan.sink with position/chest_position is required")
    assumptions: list[dict[str, Any]] = []
    rail_segment_length = _resolve_param(rail_segment_length, facts, "rail.segment_length", 2.0, assumptions)
    signal_spacing = _resolve_param(signal_spacing, facts, "rail.signal_spacing", 40.0, assumptions)
    substation_radius = _resolve_param(substation_radius, facts, "substation.supply_radius", 10.0, assumptions)
    if rail_segment_length <= 0 or signal_spacing <= 0:
        raise ValueError("rail_segment_length/signal_spacing must be positive")
    if wagon_count < 1:
        raise ValueError("wagon_count must be positive")

    nearest_rail = ((infra or {}).get("rails") or {}).get("nearest") if infra else None
    warnings: list[str] = []
    rail_plan: dict[str, Any]
    if nearest_rail and nearest_rail.get("entry", {}).get("position"):
        entry = nearest_rail["entry"]
        entry_pos = entry["position"]
        direction = entry.get("direction")
        axis = "y" if direction in (0, 8) else "x"
        length = math.hypot(entry_pos["x"] - sink["position"]["x"], entry_pos["y"] - sink["position"]["y"])
        segments = _ceil_div(length, float(rail_segment_length))
        signals = max(1, _ceil_div(length, float(signal_spacing)))
        rail_plan = {
            "kind": "spur_to_nearest_rail", "axis": axis, "from": sink["position"], "to": entry_pos,
            "length": round(length, 1), "segments": segments, "signals": signals,
            "nearest_distance": nearest_rail.get("distance"),
            "execute_with": "rail_extend_chain from the sink end; verify rail ends (get_rail_end) each step",
        }
        station_position = _pos(entry_pos["x"], entry_pos["y"])
    else:
        rail_plan = {"kind": "no_rail_in_survey",
                     "action": "resurvey a larger area; do not assume a rail connection"}
        axis = "x"
        station_position = _pos(sink["position"]["x"], sink["position"]["y"] + 4)
        warnings.append("no rail in infra survey: spur omitted, station placed 4 tiles south of the sink")

    # Station: threshold defaults to one full train (wagon_count * capacity).
    if threshold is None:
        probe = plan_station(threshold=1, wagon_count=wagon_count, wagon_capacity=wagon_capacity,
                             wagon_spacing=wagon_spacing, station_position=station_position, axis=axis, belt_name=belt_name, chest_name=chest_name, facts=facts)
        threshold = probe["capacity"]["total"]
    try:
        station = plan_station(threshold=threshold, wagon_count=wagon_count, wagon_capacity=wagon_capacity,
                               wagon_spacing=wagon_spacing, station_position=station_position, axis=axis,
                               belt_name=belt_name, chest_name=chest_name, facts=facts)
    except ToolError as exc:
        raise ValueError(str(exc)) from exc
    warnings += station.get("warnings", [])
    warnings.append("spur is a dead end: single-loco trains cannot reverse; use a bidirectional consist or a loop")

    # Feeder: sink chest -> first wagon feed chest (L-shaped, x-run then y-run).
    first_feed = station["wagons"][0]["feed_chest"]["position"]
    feeder = _feeder_tiles(sink["chest_position"], first_feed)
    if not feeder:
        warnings.append("sink chest already sits on the first feed chest; no feeder belts needed")

    # Station power note.
    nearest_power = ((infra or {}).get("power") or {}).get("nearest") if infra else None
    if nearest_power and nearest_power.get("distance") is not None:
        dist = float(nearest_power["distance"])
        station_power = {"nearest_distance": dist,
                         "kind": "within_substation_radius" if dist <= float(substation_radius) else "needs_pole_chain",
                         "action": "inserters/combinators need power; add a pole chain if beyond substation radius"}
    else:
        station_power = {"kind": "unknown", "action": "resurvey power before building the station"}
        warnings.append("no power in infra survey: station power not assessed")

    materials: dict[str, int] = dict(station["materials"])
    if rail_plan.get("segments"):
        materials["rail"] = rail_plan["segments"]
        materials["rail-signal"] = rail_plan["signals"]
    materials[belt_name] = materials.get(belt_name, 0) + len(feeder)
    assumed = [a for a in assumptions if a["source"] == "assumed_default"]
    if assumed:
        warnings.append(f"{len(assumed)} numeric inputs use assumed defaults: "
                        + ", ".join(f"{a['key']}={a['value']}" for a in assumed))
    return {
        "dry_run": True,
        "rail_plan": rail_plan,
        "station": station,
        "feeder": {"from": sink["chest_position"], "to": first_feed, "belts": feeder, "belt_count": len(feeder)},
        "station_power": station_power,
        "materials": materials,
        "warnings": warnings,
        "checks": [
            "verify rail spur end-to-end (get_rail_end tangent complement) + request_train_path before set_trains_limit",
            "verify each wagon has an inserter and independent feed (trial stop, read wagon positions)",
            "verify signal chain: chest line -> C2 -> C1 -> station priority; P = floor((ore + 1) / threshold)",
            "verify feeder belts land on the first feed chest (steel-chest, passive buffer -- NOT a logistics-network chest) via an inserter, and the sink inserter faces the chest (pitfall U)",
        ],
        "assumptions": assumptions,
        "execute_with": "rail_extend_chain, then build_plan_ghosts (preview first), then configure_station_chain",
    }
