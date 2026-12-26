"""Planning calculators (Phase 3): plan_mine, plan_station. Pure Python, dry_run only.

These functions never touch the game. They eat survey_* JSON payloads (and
prototype facts / measured parameters passed in by the caller) and return a
candidate plan: layout geometry, materials, infrastructure gaps, checks.
Layout policy stays with the agent; numeric assumptions are parameters, not
constants (see knowledge/*.md for what was measured vs what is a parameter).
"""

from __future__ import annotations

import math
from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from .common import fmt
from ..validation import evaluate_coverage
from ..facts import fact_value_from_mapping

# Factorio 2.1 cardinal directions are 16-step: north=0, east=4, south=8, west=12.
# (Verified live 2026-12-25: requesting 2/6 snaps to 0/4 on ghost creation.)
_DIR_VEC = {0: (0, -1), 4: (1, 0), 8: (0, 1), 12: (-1, 0)}


def _is_num(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _pos(x: float, y: float) -> dict[str, float]:
    return {"x": float(x), "y": float(y)}


def _ceil_div(a: float, b: float) -> int:
    return math.ceil(a / b)


def _resolve_param(
    param: Any,
    facts: dict[str, Any] | None,
    fact_key: str,
    fallback: Any,
    assumptions: list[dict[str, Any]],
    *,
    int_value: bool = False,
) -> Any:
    """Resolve a numeric planning input: explicit param > fact > assumed fallback.

    Every resolution is recorded in assumptions so a plan can answer
    'how many of my numbers were unverified assumptions?'. Fact values
    with a non-usable status are ignored (reported as assumed fallback).
    """
    if param is not None:
        assumptions.append({"key": fact_key, "value": param, "source": "caller_param", "status": "caller"})
        return param
    hit = fact_value_from_mapping(facts, fact_key)
    if hit is not None:
        value, status = hit
        if int_value:
            if not isinstance(value, int) or isinstance(value, bool):
                value = int(value) if isinstance(value, float) and value.is_integer() else None
            if value is None:
                pass
            else:
                assumptions.append({"key": fact_key, "value": value, "source": "fact", "status": status or "fact"})
                return value
        else:
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                assumptions.append({"key": fact_key, "value": value, "source": "fact", "status": status or "fact"})
                return value
    assumptions.append({"key": fact_key, "value": fallback, "source": "assumed_default", "status": "assumed"})
    return fallback


def _extract_resources(resources: Any) -> list[dict[str, Any]]:
    """Accept a survey_resources payload or a single resource entry."""
    if isinstance(resources, dict) and isinstance(resources.get("resources"), list):
        return [r for r in resources["resources"] if isinstance(r, dict)]
    if isinstance(resources, dict) and "name" in resources and "bbox" in resources:
        return [resources]
    if isinstance(resources, list):
        return [r for r in resources if isinstance(r, dict)]
    raise ToolError("resources is required: survey_resources payload or a resource entry")


def _pick_resource(entries: list[dict[str, Any]], resource_name: str | None) -> dict[str, Any]:
    if not entries:
        raise ToolError("no resources found in survey payload")
    if resource_name:
        for entry in entries:
            if entry.get("name") == resource_name:
                return entry
        raise ToolError(f"resource {resource_name!r} not present in survey payload")
    return max(entries, key=lambda e: e.get("total_amount") or 0)


def _drill_rows(bbox: dict[str, Any], footprint: int) -> list[dict[str, Any]]:
    """Drill rows along the two long edges of a bbox (edge-fill, knowledge/mining)."""
    left, top = bbox["left_top"]["x"], bbox["left_top"]["y"]
    right, bottom = bbox["right_bottom"]["x"], bbox["right_bottom"]["y"]
    half = footprint / 2.0
    spacing = footprint + 1  # one tile between drills for the output/collector row
    rows: list[dict[str, Any]] = []
    if right - left >= bottom - top:
        # Long axis = x: rows on the north and south edges, facing inward.
        for edge, direction in ((top, 8), (bottom, 0)):
            # North row centers sit half a footprint inside the top edge;
            # south row centers sit half a footprint inside the bottom edge.
            if direction == 8:
                center = top + half
            else:
                center = bottom - half
            positions = []
            x = left + half
            while x + half <= right + 1e-9:
                positions.append(_pos(x, center))
                x += spacing
            if positions:
                rows.append({"edge": "north" if direction == 8 else "south", "direction": direction, "positions": positions})
    else:
        # Long axis = y: rows on the west and east edges, facing inward.
        for edge, direction in ((left, 4), (right, 12)):
            if direction == 4:
                center = left + half
            else:
                center = right - half
            positions = []
            y = top + half
            while y + half <= bottom + 1e-9:
                positions.append(_pos(center, y))
                y += spacing
            if positions:
                rows.append({"edge": "west" if direction == 4 else "east", "direction": direction, "positions": positions})
    return rows


def _output_tiles(rows: list[dict[str, Any]], footprint: int) -> list[dict[str, Any]]:
    out = []
    for row in rows:
        dx, dy = _DIR_VEC[row["direction"]]
        step = footprint // 2 + 1  # one tile beyond the footprint edge
        for p in row["positions"]:
            out.append(_pos(p["x"] + dx * step, p["y"] + dy * step))
    return out


def plan_mine(
    *,
    resources: Any,
    terrain: dict[str, Any] | None = None,
    infra: dict[str, Any] | None = None,
    resource_name: str | None = None,
    drill_name: str = "electric-mining-drill",
    drill_footprint: int | None = None,
    mining_area: int | None = None,
    belt_name: str = "express-transport-belt",
    belt_throughput: float | None = None,
    lanes: int | None = None,
    output_rate_per_drill: float | None = None,
    substation_radius: float | None = None,
    pole_spacing: float | None = None,
    construction_radius: float | None = None,
    inventory: dict[str, int] | None = None,
    resource_points: list[dict[str, Any]] | None = None,
    coverage_target: float = 0.8,
    facts: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Dry-run mine plan from survey_* payloads. Never executes anything."""
    assumptions: list[dict[str, Any]] = []
    drill_footprint = _resolve_param(drill_footprint, facts, f"{drill_name}.footprint", 3, assumptions, int_value=True)
    # Mining area (what the drill actually mines) is separate from the
    # placement footprint. Vanilla electric mining drill: 5x5 (footprint 3x3,
    # mining radius 2); other drills fall back to their footprint.
    mining_fallback = 5 if drill_name == "electric-mining-drill" else drill_footprint
    mining_area = _resolve_param(mining_area, facts, f"{drill_name}.mining_area", mining_fallback, assumptions, int_value=True)
    belt_throughput = _resolve_param(belt_throughput, facts, f"{belt_name}.throughput", 45.0, assumptions)
    lanes = _resolve_param(lanes, facts, f"{belt_name}.lanes", 2, assumptions, int_value=True)
    if not isinstance(lanes, int) or lanes < 1:
        raise ToolError("lanes must be a positive integer")
    lane_capacity = float(belt_throughput) / lanes if belt_throughput else None
    substation_radius = _resolve_param(substation_radius, facts, "substation.supply_radius", 10.0, assumptions)
    pole_spacing = _resolve_param(pole_spacing, facts, "medium-electric-pole.spacing", 9.0, assumptions)
    construction_radius = _resolve_param(construction_radius, facts, "roboport.construction_radius", 45.0, assumptions)
    if not isinstance(drill_footprint, int) or drill_footprint < 1:
        raise ToolError("drill_footprint must be a positive integer (tiles)")
    if not isinstance(mining_area, int) or mining_area < 1:
        raise ToolError("mining_area must be a positive integer (tiles)")
    if belt_throughput is not None and belt_throughput <= 0:
        raise ToolError("belt_throughput must be positive")
    resource = _pick_resource(_extract_resources(resources), resource_name)
    bbox = resource.get("bbox")
    if not isinstance(bbox, dict) or "left_top" not in bbox or "right_bottom" not in bbox:
        raise ToolError("selected resource has no bbox")
    width = bbox["right_bottom"]["x"] - bbox["left_top"]["x"]
    height = bbox["right_bottom"]["y"] - bbox["left_top"]["y"]
    if width < drill_footprint or height < drill_footprint:
        raise ToolError("bbox is smaller than one drill footprint")
    tiles = resource.get("tiles") or 0
    total = resource.get("total_amount") or 0
    warnings: list[str] = []
    checks: list[str] = []
    rows = _drill_rows(bbox, drill_footprint)
    drills = [{"name": drill_name, "position": p, "direction": row["direction"]} for row in rows for p in row["positions"]]
    outputs = _output_tiles(rows, drill_footprint)
    long_axis = "x" if width >= height else "y"
    span = max(len(row["positions"]) for row in rows) if rows else 0
    collector_belts = len(drills)  # one belt per output tile
    trunk_belts = 2 * span  # two parallel trunk lines (dual trunk, knowledge/belts)
    materials: dict[str, int] = {drill_name: len(drills), belt_name: collector_belts + trunk_belts}

    throughput: dict[str, Any] = {"estimated": False}
    if output_rate_per_drill is not None:
        if output_rate_per_drill <= 0:
            raise ToolError("output_rate_per_drill must be positive")
        total_rate = len(drills) * output_rate_per_drill
        throughput = {
            "estimated": True,
            "per_drill": output_rate_per_drill,
            "drills": len(drills),
            "total": total_rate,
            # One trunk line fed from a single side uses one lane only
            # (knowledge/belts.md); two single-sided trunk lines therefore
            # carry belt_throughput in total, not 2 * belt_throughput.
            "lanes": lanes,
            "lane_capacity": lane_capacity,
            "single_trunk_capacity": lane_capacity,
            "dual_trunk_capacity": belt_throughput,
        }
        if lane_capacity and total_rate > lane_capacity:
            warnings.append(
                f"estimated output {total_rate:g}/s exceeds one lane ({lane_capacity:g}/s): "
                "single trunk is a bottleneck; keep dual trunks and dual-side feed (knowledge/belts)"
            )
        if belt_throughput and total_rate > belt_throughput:
            warnings.append("estimated output exceeds dual-trunk capacity; split into more trunk lines")
    else:
        warnings.append("throughput not estimated: pass output_rate_per_drill (from prototype facts/measurement)")

    if terrain:
        tiles_info = terrain.get("tiles") or {}
        if (tiles_info.get("water") or 0) > 0 or (tiles_info.get("cliff") or 0) > 0:
            warnings.append(f"terrain has water={tiles_info.get('water', 0)} cliff={tiles_info.get('cliff', 0)} tiles: verify no drill/collector tile sits on water or cliff")
        if terrain.get("obstacles"):
            warnings.append(f"{len(terrain['obstacles'])} obstacles in surveyed area: clear trees/rocks before placing ghosts")
        if (terrain.get("meta") or {}).get("truncated"):
            warnings.append("terrain survey was truncated: resurvey in smaller chunks before building")
        checks.append("can_place-check every drill/collector tile individually (obstacles are not just entity scan)")
    _meta = resources.get("meta") if isinstance(resources, dict) else None
    if isinstance(_meta, dict) and _meta.get("truncated"):
        warnings.append("resource survey list was truncated (per-entity list only; bbox/amounts are still computed over all entities)")

    power_plan: dict[str, Any] = {"needed": True}
    logistics_plan: dict[str, Any] = {"needed": True}
    rails_plan: dict[str, Any] = {"needed": True}
    if infra:
        nearest_power = (infra.get("power") or {}).get("nearest")
        if nearest_power:
            dist = nearest_power.get("distance")
            if dist is not None and dist <= substation_radius:
                power_plan = {"kind": "substation_radiation", "nearest_distance": dist, "materials": {"substation": 1}}
                materials["substation"] = materials.get("substation", 0) + 1
            elif dist is not None:
                poles = _ceil_div(dist, pole_spacing)
                power_plan = {"kind": "pole_chain", "nearest_distance": dist, "poles_estimate": poles, "pole_spacing": pole_spacing, "verify": "check electric_network_id matches main net after each pole"}
                materials["medium-electric-pole"] = poles
            else:
                power_plan = {"kind": "unknown_distance", "nearest": nearest_power}
        else:
            power_plan = {"kind": "no_power_in_survey", "action": "resurvey a larger area; do not assume a network"}
            warnings.append("no power source found in infra survey")
        nearest_port = (infra.get("roboports") or {}).get("nearest_powered")
        if nearest_port:
            dist = nearest_port.get("distance")
            if dist is not None and dist <= construction_radius:
                logistics_plan = {"kind": "covered", "nearest_powered_roboport_distance": dist}
            elif dist is not None:
                hops = _ceil_div(dist, construction_radius)
                logistics_plan = {"kind": "frog_hop", "nearest_powered_roboport_distance": dist, "roboports_to_bridge": hops, "construction_radius": construction_radius}
                materials["roboport"] = materials.get("roboport", 0) + hops
            else:
                logistics_plan = {"kind": "unknown_distance", "nearest": nearest_port}
        else:
            logistics_plan = {"kind": "no_powered_roboport_in_survey", "action": "resurvey larger area; ghost-only cold start risk"}
            warnings.append("no powered roboport in infra survey: ghosts may not be built")
        nearest_rail = (infra.get("rails") or {}).get("nearest")
        if nearest_rail:
            rails_plan = {"kind": "extend", "nearest_distance": nearest_rail.get("distance"), "method": "greedy get_rail_extensions from endpoint (Phase 4 rail_extend_greedy)"}
        else:
            rails_plan = {"kind": "no_rail_in_survey", "action": "resurvey larger area before planning rail extension"}
            warnings.append("no rail found in infra survey")
    else:
        warnings.append("no infra survey supplied: power/logistics/rails gaps not assessed")

    shortfalls: dict[str, int] = {}
    if inventory:
        for item, need in materials.items():
            have = inventory.get(item, 0)
            if have < need:
                shortfalls[item] = need - have
        if shortfalls:
            warnings.append(f"material shortfall {shortfalls}: report it, do not force-build")
    checks += [
        "verify each drill output tile is a belt tile (drills output one tile on the facing side)",
        "verify underground belt pairing (type=output) if collectors cross roads/roboport boxes",
        "verify power: electric_network_id matches main net for drills and roboports",
    ]
    assumed = [a for a in assumptions if a["source"] == "assumed_default"]
    if assumed:
        warnings.append(
            f"{len(assumed)} numeric inputs use assumed defaults (no fact supplied): "
            + ", ".join(f"{a['key']}={a['value']}" for a in assumed)
            + "; probe describe_prototype / FactResolver before building"
        )
    # Independent validation (P0): re-derive coverage from raw points + drills,
    # never from the generator's own aggregates. Fall back to the survey
    # payload's per-point 'list' when the caller did not pass points explicitly.
    points: list[dict[str, Any]] | None = resource_points
    if points is None and isinstance(resources, dict) and isinstance(resources.get("list"), list):
        points = [p for p in resources["list"] if isinstance(p, dict)]
    truncated = bool(isinstance(resources, dict) and isinstance(resources.get("meta"), dict) and resources["meta"].get("truncated"))
    try:
        check_results = evaluate_coverage(
            resource_points=points, drills=drills, footprint=drill_footprint, mining_area=mining_area,
            resource_name=resource.get("name"), coverage_target=coverage_target, truncated=truncated,
        )
    except ValueError as exc:
        raise ToolError(str(exc)) from exc
    for check in check_results:
        if check["status"] == "FAIL":
            warnings.append(
                f"validation FAIL {check['rule_id']}: actual={check['actual']:.3f} < required={check['required']:.3f} "
                f"(covered {check['evidence'].get('covered_tiles')}/{check['evidence'].get('total_tiles')} tiles)"
            )
        elif check["status"] == "UNKNOWN":
            warnings.append(f"validation UNKNOWN {check['rule_id']}: {check['evidence'].get('reason', 'no evidence')}")
    return {
        "dry_run": True,
        "resource": {
            "name": resource.get("name"), "bbox": bbox, "tiles": tiles,
            "total_amount": total,
            "avg_amount_per_tile": (total / tiles) if tiles else None,
            "min_amount": resource.get("min_amount"), "max_amount": resource.get("max_amount"),
        },
        "drills": drills,
        "output_tiles": outputs,
        "collector_belts": {"count": collector_belts, "name": belt_name, "one_per_output": True},
        "trunks": {"count": 2, "belts_each": span, "long_axis": long_axis, "dual_side_feed": True},
        "throughput": throughput,
        "power_plan": power_plan,
        "logistics_plan": logistics_plan,
        "rails_plan": rails_plan,
        "materials": materials,
        "shortfalls": shortfalls,
        "warnings": warnings,
        "checks": checks,
        "check_results": check_results,
        "assumptions": assumptions,
        "fact_summary": {
            "assumed": len(assumed),
            "from_facts": sum(1 for a in assumptions if a["source"] == "fact"),
            "from_caller": sum(1 for a in assumptions if a["source"] == "caller_param"),
        },
        "execute_with": "build_plan_ghosts (preview first, then apply)",
    }


def plan_station(
    *,
    threshold: int,
    wagon_count: int = 2,
    wagon_capacity: int | None = None,
    wagon_spacing: float | None = None,
    loco_offset: float = -2.0,
    station_position: dict[str, float] | None = None,
    axis: str = "x",
    inserter_name: str = "bulk-inserter",
    chest_name: str = "steel-chest",
    belt_name: str = "express-transport-belt",
    facts: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Dry-run station load plan + signal chain spec (threshold is an input, never a constant)."""
    assumptions: list[dict[str, Any]] = []
    wagon_capacity = _resolve_param(wagon_capacity, facts, "cargo-wagon.capacity", 2000, assumptions, int_value=True)
    wagon_spacing = _resolve_param(wagon_spacing, facts, "cargo-wagon.spacing", 7.0, assumptions)
    if not isinstance(threshold, int) or isinstance(threshold, bool) or threshold <= 0:
        raise ToolError("threshold must be a positive integer")
    if wagon_count < 1 or wagon_capacity <= 0 or wagon_spacing <= 0:
        raise ToolError("wagon_count/wagon_capacity/wagon_spacing must be positive")
    if axis not in ("x", "y"):
        raise ToolError("axis must be 'x' or 'y'")
    base = station_position or {"x": 0.0, "y": 0.0}
    wagons: list[dict[str, Any]] = []
    for i in range(wagon_count):
        offset = loco_offset + i * wagon_spacing
        center = _pos(base["x"] + offset if axis == "x" else base["x"], base["y"] + offset if axis == "y" else base["y"])
        # Feed chest one tile perpendicular to the train axis; inserter between chest and wagon.
        perp = _pos(center["x"], center["y"] + 2) if axis == "x" else _pos(center["x"] + 2, center["y"])
        inserter = _pos(center["x"], center["y"] + 1) if axis == "x" else _pos(center["x"] + 1, center["y"])
        wagons.append({"index": i, "center": center, "inserter": {"name": inserter_name, "position": inserter}, "feed_chest": {"name": chest_name, "position": perp}, "feed_belt": {"name": belt_name, "position": perp}})
    total_capacity = wagon_count * wagon_capacity
    wagons_for_threshold = _ceil_div(threshold, wagon_capacity)
    warnings: list[str] = []
    if wagons_for_threshold > wagon_count:
        warnings.append(f"threshold {threshold} needs {wagons_for_threshold} wagons of capacity {wagon_capacity} but train has {wagon_count}: signal-P can never fire")
    assumed = [a for a in assumptions if a["source"] == "assumed_default"]
    if assumed:
        warnings.append(
            f"{len(assumed)} numeric inputs use assumed defaults (no fact supplied): "
            + ", ".join(f"{a['key']}={a['value']}" for a in assumed)
            + "; probe describe_prototype / FactResolver before building"
        )
    chain = [
        {"step": "chest_chain", "topology": "star", "detail": "each feed chest wired directly to C2 connector 1 (red only); may cross rails"},
        {"step": "C2", "combinator": "arithmetic", "operation": "add", "input_signal": "ore", "constant": 1, "output_signal": "signal-0", "wires": "red only"},
        {"step": "C1", "combinator": "arithmetic", "operation": "divide", "input_signal": "signal-0", "constant": threshold, "output_signal": "signal-P", "wires": "red only"},
        {"step": "station", "set_priority": True, "priority_signal": "signal-P"},
    ]
    return {
        "dry_run": True,
        "threshold": threshold,
        "wagons": wagons,
        "capacity": {"per_wagon": wagon_capacity, "total": total_capacity, "wagons_for_threshold": wagons_for_threshold},
        "priority_formula": "P = floor((ore + 1) / threshold); P >= 1 requires ore >= threshold - 1",
        "signal_chain": chain,
        "materials": {inserter_name: wagon_count, chest_name: wagon_count, belt_name: wagon_count, "arithmetic-combinator": 2, "small-programmable-connector": 2},
        "warnings": warnings,
        "assumptions": assumptions,
        "fact_summary": {
            "assumed": len(assumed),
            "from_facts": sum(1 for a in assumptions if a["source"] == "fact"),
            "from_caller": sum(1 for a in assumptions if a["source"] == "caller_param"),
        },
        "checks": [
            "every wagon has >= 1 inserter and an independent feed (chest + belt)",
            "verify chain end-to-end after build: chest line -> C2 in/out -> C1 in/out -> station",
            "if ore < threshold - 1, signal-P is absent by design (self-balancing); do not treat as broken",
            "trial stop: read each wagon position; a missed wagon means a missing load unit",
        ],
        "execute_with": "configure_station_chain (Phase 4) after build_plan_ghosts preview",
    }


def register(app: MCPServer, bridge: Any) -> None:
    async def plan_mine_tool(
        resources: dict[str, Any] | None = None,
        terrain: dict[str, Any] | None = None,
        infra: dict[str, Any] | None = None,
        resource_name: str | None = None,
        drill_name: str = "electric-mining-drill",
        drill_footprint: int | None = None,
        mining_area: int | None = None,
        belt_name: str = "express-transport-belt",
        belt_throughput: float | None = None,
        output_rate_per_drill: float | None = None,
        substation_radius: float | None = None,
        pole_spacing: float | None = None,
        construction_radius: float | None = None,
        inventory: dict[str, int] | None = None,
        resource_points: list[dict[str, Any]] | None = None,
        coverage_target: float = 0.8,
        facts: dict[str, Any] | None = None,
    ) -> str:
        """Dry-run mine plan from survey_* payloads (pure, no game writes)."""
        if not resources:
            raise ToolError("resources is required (survey_resources payload)")
        if resource_points is None and isinstance(resources, dict) and isinstance(resources.get("list"), list):
            resource_points = [p for p in resources["list"] if isinstance(p, dict)]
        return fmt(plan_mine(
            resources=resources, terrain=terrain, infra=infra, resource_name=resource_name,
            drill_name=drill_name, drill_footprint=drill_footprint, mining_area=mining_area, belt_name=belt_name,
            belt_throughput=belt_throughput, output_rate_per_drill=output_rate_per_drill,
            substation_radius=substation_radius, pole_spacing=pole_spacing,
            construction_radius=construction_radius, inventory=inventory,
            resource_points=resource_points, coverage_target=coverage_target, facts=facts,
        ))
    app.tool(name="plan_mine", description="Dry-run mine plan from survey_* payloads (pure function).")(plan_mine_tool)

    async def plan_station_tool(
        threshold: int,
        wagon_count: int = 2,
        wagon_capacity: int | None = None,
        wagon_spacing: float | None = None,
        loco_offset: float = -2.0,
        station_position: dict[str, float] | None = None,
        axis: str = "x",
        inserter_name: str = "bulk-inserter",
        chest_name: str = "steel-chest",
        belt_name: str = "express-transport-belt",
        facts: dict[str, Any] | None = None,
    ) -> str:
        """Dry-run station load plan + signal chain spec; threshold is an input."""
        return fmt(plan_station(
            threshold=threshold, wagon_count=wagon_count, wagon_capacity=wagon_capacity,
            wagon_spacing=wagon_spacing, loco_offset=loco_offset,
            station_position=station_position, axis=axis, inserter_name=inserter_name,
            chest_name=chest_name, belt_name=belt_name, facts=facts,
        ))
    app.tool(name="plan_station", description="Dry-run station load plan + signal chain spec (pure function).")(plan_station_tool)
