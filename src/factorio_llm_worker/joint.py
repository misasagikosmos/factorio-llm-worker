"""P6 joint planning: power + logistics + transport for a selected candidate.

plan_mine / candidates answer "where do drills go"; this module answers
"how does the selected layout get powered, built and emptied" from one
infra survey. It is pure and dry_run: positions are computed from the
candidate's drills/output tiles and the infra survey's nearest entries,
never from a live game state, and every numeric input is an explicit
parameter with a recorded assumption (explicit > fact > assumed).

Rules (knowledge/power.md, logistics.md, belts.md, measured 2026-12-25):
  - power: nearest source within substation radius -> one substation;
    otherwise a pole chain (spacing = connection spacing) plus local
    medium poles every `local_pole_spacing` tiles over the drill bbox,
    never on a drill footprint or output tile (supply radius ~3 tiles).
  - logistics: nearest powered roboport within construction radius ->
    covered; otherwise frog-hop roboports every construction_radius.
  - transport: one collector belt per drill output tile, two trunk
    lines along the long axis (dual-side feed), trunk pairs scaled by
    total output rate vs dual-trunk capacity.
"""

from __future__ import annotations

import math
import heapq
import os
from typing import Any

from .tools.planning import _ceil_div, _pos, _resolve_param


def _tile(pos: dict[str, Any]) -> tuple[int, int]:
    return (math.floor(pos["x"]), math.floor(pos["y"]))


def _footprint_tiles(centre: tuple[int, int], footprint: int) -> set[tuple[int, int]]:
    sx, sy = centre[0] - footprint // 2, centre[1] - footprint // 2
    return {(sx + dx, sy + dy) for dx in range(footprint) for dy in range(footprint)}


def _chain_positions(start: dict[str, float], end: dict[str, float], spacing: float) -> list[dict[str, float]]:
    """Intermediate positions every `spacing` along the straight start->end line."""
    dist = math.hypot(end["x"] - start["x"], end["y"] - start["y"])
    if dist <= spacing:
        return []
    out = []
    steps = math.ceil(dist / spacing) - 1
    for i in range(1, steps + 1):
        f = (i * spacing) / dist
        out.append(_pos(start["x"] + (end["x"] - start["x"]) * f, start["y"] + (end["y"] - start["y"]) * f))
    return out


def _splitter_name(belt_name: str) -> str:
    """express-transport-belt -> express-splitter; transport-belt -> splitter."""
    if belt_name.endswith("-transport-belt"):
        return belt_name[: -len("-transport-belt")] + "-splitter"
    if belt_name == "transport-belt":
        return "splitter"
    return f"{belt_name}-splitter"


def plan_mine_joint(
    *,
    candidate: dict[str, Any],
    infra: dict[str, Any] | None = None,
    drill_name: str = "electric-mining-drill",
    drill_footprint: int | None = None,
    belt_name: str = "express-transport-belt",
    belt_throughput: float | None = None,
    lanes: int | None = None,
    output_rate_per_drill: float | None = None,
    substation_radius: float | None = None,
    pole_spacing: float | None = None,
    local_pole_spacing: float | None = None,
    construction_radius: float | None = None,
    inventory: dict[str, int] | None = None,
    facts: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Joint power/logistics/transport plan for one selected candidate."""
    drills = candidate.get("drills") or []
    outputs = candidate.get("output_tiles") or []
    if not drills:
        raise ValueError("candidate has no drills to plan infrastructure for")
    assumptions: list[dict[str, Any]] = []
    drill_footprint = _resolve_param(drill_footprint, facts, f"{drill_name}.footprint", 3, assumptions, int_value=True)
    belt_throughput = _resolve_param(belt_throughput, facts, f"{belt_name}.throughput", 45.0, assumptions)
    lanes = _resolve_param(lanes, facts, f"{belt_name}.lanes", 2, assumptions, int_value=True)
    if not isinstance(lanes, int) or lanes < 1:
        raise ValueError("lanes must be a positive integer")
    # A belt fed from only one side uses a single lane (knowledge/belts.md:
    # drill single-side output occupies one transport line). Dual-side feed
    # uses both lanes, i.e. the full belt throughput.
    lane_capacity = float(belt_throughput) / lanes if belt_throughput else None
    # Per-drill output rate: explicit param > mining_speed fact > 0.5 assumed.
    output_rate_per_drill = _resolve_param(output_rate_per_drill, facts, f"drill.{drill_name}.mining_speed", 0.5, assumptions)
    if output_rate_per_drill is None or float(output_rate_per_drill) <= 0:
        raise ValueError("output_rate_per_drill must be positive")
    output_rate_per_drill = float(output_rate_per_drill)
    substation_radius = _resolve_param(substation_radius, facts, "substation.supply_radius", 10.0, assumptions)
    pole_spacing = _resolve_param(pole_spacing, facts, "medium-electric-pole.spacing", 8.0, assumptions)  # <9 connection distance: tile rounding must not break the chain (live 2026-12-25)
    construction_radius = _resolve_param(construction_radius, facts, "roboport.construction_radius", 45.0, assumptions)
    local_pole_spacing = _resolve_param(local_pole_spacing, facts, "medium-electric-pole.local_spacing", 4.0, assumptions)
    if not isinstance(drill_footprint, int) or drill_footprint < 1:
        raise ValueError("drill_footprint must be a positive integer (tiles)")
    centres = [_tile(d["position"]) for d in drills]
    output_tiles = {_tile(o) for o in outputs}
    footprint_tiles: set[tuple[int, int]] = set()
    for c in centres:
        footprint_tiles |= _footprint_tiles(c, drill_footprint)
    xs = [c[0] for c in centres]
    ys = [c[1] for c in centres]
    centroid = _pos((min(xs) + max(xs) + 1) / 2, (min(ys) + max(ys) + 1) / 2)
    long_x = (max(xs) - min(xs)) >= (max(ys) - min(ys))
    # Trunk / connector geometry depends only on the drill bbox. Compute it
    # before power so local poles can avoid trunk and connector tiles
    # (a pole on a belt tile is unbuildable in joint_to_items).
    span_pre = (max(xs) - min(xs) + 1) if long_x else (max(ys) - min(ys) + 1)
    trunk_pairs_pre = 1
    if lane_capacity:
        # One trunk pair = two single-sided lines, so its effective
        # capacity is 2 * lane_capacity (not 2 * belt_throughput).
        trunk_pairs_pre = max(1, _ceil_div(len(drills) * output_rate_per_drill, 2.0 * lane_capacity))
    perp_lo_pre = min(ys) if long_x else min(xs)
    perp_hi_pre = max(ys) if long_x else max(xs)
    trunk_fixed_pre = sorted({perp_lo_pre - 2 * i for i in range(1, trunk_pairs_pre + 1)} |
                             {perp_hi_pre + 2 * i for i in range(1, trunk_pairs_pre + 1)})
    if long_x:
        trunk_tiles_pre = {(k, f) for f in trunk_fixed_pre for k in range(min(xs), max(xs) + 1)}
        connector_tiles_pre = {(max(xs) + 1, f) for f in range(min(trunk_fixed_pre), max(trunk_fixed_pre) + 1)}
    else:
        trunk_tiles_pre = {(f, k) for f in trunk_fixed_pre for k in range(min(ys), max(ys) + 1)}
        connector_tiles_pre = {(f, max(ys) + 1) for f in range(min(trunk_fixed_pre), max(trunk_fixed_pre) + 1)}
        # West-trunk U-return (P1): the west trunk continues south past
        # the connector row, then east and north into the connector's
        # first tile from the south (south lane). Poles must avoid the
        # U tiles as well as the connector row itself.
        connector_tiles_pre |= {(f, max(ys) + 2) for f in range(min(trunk_fixed_pre), max(trunk_fixed_pre) + 1)}
    belt_reserved = trunk_tiles_pre | connector_tiles_pre
    materials: dict[str, int] = {drill_name: len(drills)}
    warnings: list[str] = []
    checks: list[str] = []

    # --- Frog-hop positions first: poles must avoid hop footprints.
    # A pole inside a roboport's collision box (+-1.7 tiles, wider than
    # the visual 3x3) destroys the roboport ghost when it builds, and
    # the unbuilt hop strands the whole far half of the mine (live
    # 2026-12-25, (532,-85)). Reserve a 5x5 tile zone around each hop
    # centre for pole placement.
    # Coverage witness: farthest drill-bbox corner (with trunk margin) from
    # the nearest powered roboport. Per-tile coverage matters, not the
    # centroid: live 2026-12-26 the north row sat 61 tiles out with the
    # centroid inside the radius -> 158 stranded ghosts.
    _far_corner = 0.0
    _np_w = (infra.get("roboports") or {}).get("nearest_powered") if infra else None
    _npp_w = ((_np_w.get("entry") or {}).get("position") or {}) if _np_w else {}
    # Trust the entry coordinate only when it agrees with the reported
    # distance (real surveys agree; synthetic fixtures may not). Otherwise
    # fall back to the distance-only decision.
    _witness_trust = False
    if _np_w and _np_w.get("distance") is not None and _npp_w.get("x") is not None:
        _actual_w = math.hypot(_npp_w["x"] - centroid["x"], _npp_w["y"] - centroid["y"])
        _witness_trust = abs(_actual_w - float(_np_w["distance"])) <= 5.0
    if _witness_trust and drills:
        _xs = [_tile(d["position"])[0] for d in drills]
        _ys = [_tile(d["position"])[1] for d in drills]
        _far_corner_pt = None
        for _cx in (min(_xs) - 4, max(_xs) + 4):
            for _cy in (min(_ys) - 4, max(_ys) + 4):
                _d = math.hypot(_cx - _npp_w["x"], _cy - _npp_w["y"])
                if _d > _far_corner:
                    _far_corner, _far_corner_pt = _d, (_cx, _cy)
    else:
        _far_corner_pt = None
    _pre_hops: list[dict[str, float]] | None = None
    if infra:
        _np = (infra.get("roboports") or {}).get("nearest_powered")
        if _np and _np.get("distance") is not None and (float(_np["distance"]) > construction_radius or _far_corner > construction_radius):
            _entry = ((_np.get("entry") or {}).get("position")) or centroid
            _hop_target = ({"x": _far_corner_pt[0] + 0.5, "y": _far_corner_pt[1] + 0.5}
                           if _far_corner_pt else centroid)
            _hops = _chain_positions(_entry, _hop_target, max(1.0, float(construction_radius) - 1.0))
            _safe: list[dict[str, float]] = []
            for _hop in _hops:
                _tile_h = (math.floor(_hop["x"]), math.floor(_hop["y"]))
                def _hop_clear(t: tuple[int, int]) -> bool:
                    if t in output_tiles or t in belt_reserved:
                        return False
                    return all((t[0] + dx, t[1] + dy) not in footprint_tiles for dx in (-1, 0, 1) for dy in (-1, 0, 1))
                _steps = 0
                while not _hop_clear(_tile_h) and _steps < 12:
                    if abs(_tile_h[0] + 0.5 - centroid["x"]) >= abs(_tile_h[1] + 0.5 - centroid["y"]):
                        _tile_h = (_tile_h[0] + (1 if _tile_h[0] + 0.5 >= centroid["x"] else -1), _tile_h[1])
                    else:
                        _tile_h = (_tile_h[0], _tile_h[1] + (1 if _tile_h[1] + 0.5 >= centroid["y"] else -1))
                    _steps += 1
                if not _hop_clear(_tile_h):
                    warnings.append("frog-hop position overlaps drill footprints/outputs; kept original (may eat a drill)")
                    _safe.append(_hop)
                else:
                    _safe.append(_pos(_tile_h[0] + 0.5, _tile_h[1] + 0.5))
            _pre_hops = _safe
    _hop_reserved: set[tuple[int, int]] = set()
    for _hop in _pre_hops or []:
        _hx, _hy = math.floor(_hop["x"]), math.floor(_hop["y"])
        _hop_reserved |= {(_hx + dx, _hy + dy) for dx in range(-2, 3) for dy in range(-2, 3)}

    # --- Power: local poles over the drill bbox, never on footprints/outputs.
    local_poles: list[dict[str, float]] = []
    px = min(xs) - 1
    while px <= max(xs) + 1:
        py = min(ys) - 1
        while py <= max(ys) + 1:
            if (px, py) not in footprint_tiles and (px, py) not in output_tiles and (px, py) not in belt_reserved and (px, py) not in _hop_reserved:
                local_poles.append(_pos(px + 0.5, py + 0.5))
            py += max(1, int(local_pole_spacing))
        px += max(1, int(local_pole_spacing))
    # Coverage pass: grid alone leaves holes where footprints/outputs exclude
    # grid points. Every drill must have a pole within supply radius (~3 tiles).
    occupied = footprint_tiles | output_tiles | {(math.floor(p["x"]), math.floor(p["y"])) for p in local_poles}
    for cx, cy in centres:
        if any(math.hypot(px + 0.5 - (cx + 0.5), py + 0.5 - (cy + 0.5)) <= 3.0
               for px, py in [(math.floor(p["x"]), math.floor(p["y"])) for p in local_poles]):
            continue
        for d in (1, 2, 3):
            done = False
            for dx in range(-d, d + 1):
                for dy in range(-d, d + 1):
                    if max(abs(dx), abs(dy)) != d or math.hypot(dx, dy) > 3.0:
                        continue
                    tile = (cx + dx, cy + dy)
                    if tile not in occupied and tile not in belt_reserved and tile not in _hop_reserved:
                        local_poles.append(_pos(tile[0] + 0.5, tile[1] + 0.5))
                        occupied.add(tile)
                        done = True
                        break
                if done:
                    break
            if done:
                break
    materials["medium-electric-pole"] = len(local_poles)
    power_plan: dict[str, Any] = {"needed": True, "local_poles": local_poles, "local_pole_count": len(local_poles)}
    logistics_plan: dict[str, Any] = {"needed": True}
    if infra:
        nearest_power = (infra.get("power") or {}).get("nearest")
        if nearest_power and nearest_power.get("distance") is not None:
            dist = float(nearest_power["distance"])
            entry_pos = ((nearest_power.get("entry") or {}).get("position")) or centroid
            if dist <= substation_radius:
                power_plan["kind"] = "substation_radiation"
                power_plan["nearest_distance"] = dist
                power_plan["substation_position"] = centroid
                materials["substation"] = 1
            else:
                chain = _chain_positions(entry_pos, centroid, float(pole_spacing))
                # A chain pole landing on a drill footprint or output tile
                # is unbuildable (and would eat a belt tile after snapping).
                # Nudge it to the nearest free tile centre.
                _nudged_chain = []
                for pole in chain:
                    tile = (math.floor(pole["x"]), math.floor(pole["y"]))
                    if tile not in footprint_tiles and tile not in output_tiles and tile not in _hop_reserved:
                        _nudged_chain.append(pole)
                        continue
                    for ring in (1, 2, 3):
                        placed = False
                        for dx in range(-ring, ring + 1):
                            for dy in range(-ring, ring + 1):
                                if max(abs(dx), abs(dy)) != ring:
                                    continue
                                cand_tile = (tile[0] + dx, tile[1] + dy)
                                if cand_tile not in footprint_tiles and cand_tile not in output_tiles and cand_tile not in _hop_reserved:
                                    _nudged_chain.append(_pos(cand_tile[0] + 0.5, cand_tile[1] + 0.5))
                                    placed = True
                                    break
                            if placed:
                                break
                        if placed:
                            break
                    else:
                        _nudged_chain.append(pole)
                chain = _nudged_chain
                power_plan["kind"] = "pole_chain"
                power_plan["nearest_distance"] = dist
                power_plan["chain_poles"] = chain
                power_plan["chain_pole_count"] = len(chain)
                materials["medium-electric-pole"] += len(chain)
                power_plan["verify"] = "check electric_network_id matches main net after each pole"
        else:
            power_plan["kind"] = "no_power_in_survey"
            power_plan["action"] = "resurvey a larger area; do not assume a network"
            warnings.append("no power source in infra survey: power plan is local poles only")
        nearest_port = (infra.get("roboports") or {}).get("nearest_powered")
        if nearest_port and nearest_port.get("distance") is not None:
            dist = float(nearest_port["distance"])
            # Coverage is per-tile, not per-centroid: a site taller than the
            # construction radius leaves the far row of ghosts unbuilt
            # (live 2026-12-26: north row 61 tiles from the only powered
            # roboport -> 158 stranded ghosts). Use the farthest bbox
            # corner (drills + trunk margin) as the coverage witness.
            if dist <= construction_radius and _far_corner <= construction_radius:
                logistics_plan = {"kind": "covered", "nearest_powered_roboport_distance": dist}
            else:
                # Hop positions were computed in the pre-pass (before
                # power) so poles can avoid their collision zones.
                hops = _pre_hops or []
                logistics_plan = {"kind": "frog_hop", "nearest_powered_roboport_distance": dist,
                                  "roboports_to_bridge": len(hops), "positions": hops,
                                  "construction_radius": construction_radius,
                                  "hop_spacing": max(1.0, float(construction_radius) - 1.0),
                                  "verify": "each hop must be powered (power plan) before the next is built"}
                materials["roboport"] = len(hops)
        else:
            logistics_plan = {"kind": "no_powered_roboport_in_survey",
                              "action": "resurvey larger area; ghost-only cold start risk"}
            warnings.append("no powered roboport in infra survey: ghosts may not be built")
    else:
        warnings.append("no infra survey supplied: power chain and logistics gaps not assessed")

    # --- Transport: outer trunk lines + BFS collector runs through the
    # corridors between drill rows. Trunks sit just outside the drill
    # footprint bbox (min-2 / max+2), so they are never blocked by drills;
    # each collector routes (BFS, footprints blocked) to the nearest trunk.
    span = span_pre
    trunk_pairs = trunk_pairs_pre
    total_rate = len(drills) * output_rate_per_drill
    trunk_flow = 4 if long_x else 8  # east along x / south along y
    perp_lo = min(ys) if long_x else min(xs)
    perp_hi = max(ys) if long_x else max(xs)
    trunk_fixed = trunk_fixed_pre
    def _trunk_belts(axis: str, fixed: int, lo: int, hi: int) -> int:
        return sum(1 for k in range(lo, hi + 1)
                   if ((k, fixed) if axis == "x" else (fixed, k)) not in footprint_tiles)
    if long_x:
        trunk_lines_detail = [
            {"axis": "x", "fixed": fixed, "from": min(xs), "to": max(xs),
             "direction": trunk_flow, "belts": _trunk_belts("x", fixed, min(xs), max(xs))}
            for fixed in trunk_fixed
        ]
    else:
        trunk_lines_detail = [
            {"axis": "y", "fixed": fixed, "from": min(ys), "to": max(ys),
             "direction": trunk_flow, "belts": _trunk_belts("y", fixed, min(ys), max(ys))}
            for fixed in trunk_fixed
        ]
    # End connector gathers every trunk line into one inserter/chest. It is
    # a BFS path (not a straight row) around blocked tiles: drill
    # footprints, pole tiles and frog-hop roboport footprints -- a straight
    # row through a hop footprint leaves a gap no belt can cross.
    # West-trunk U-return tiles (long_y only): south past the connector
    # row, east along conn+1, then north into the connector start from
    # the south. The connector start is the first non-footprint tile
    # east of the west trunk (footprints of the southernmost drills
    # reach one tile into the connector row).
    _return_tiles: set[tuple[int, int]] = set()
    _conn_start_x: int | None = None
    if not long_x:
        _conn_start_x = min(trunk_fixed) + 1
        while _conn_start_x <= max(trunk_fixed) and (_conn_start_x, max(ys) + 1) in footprint_tiles:
            _conn_start_x += 1
        _return_tiles = {(min(trunk_fixed), max(ys) + 1)}
        _return_tiles |= {(f, max(ys) + 2) for f in range(min(trunk_fixed), _conn_start_x + 1)}
    _conn_blocked = footprint_tiles | {(math.floor(p["x"]), math.floor(p["y"])) for p in local_poles}
    _conn_blocked |= {(math.floor(p["x"]), math.floor(p["y"])) for p in (power_plan.get("chain_poles") or [])}
    _conn_blocked |= _return_tiles
    for _hop in (logistics_plan.get("positions") or []):
        _hx, _hy = math.floor(_hop["x"]), math.floor(_hop["y"])
        _conn_blocked |= {(_hx + dx, _hy + dy) for dx in (-1, 0, 1) for dy in (-1, 0, 1)}
    if long_x:
        _start, _goal, _conn_dir = (max(xs) + 1, min(trunk_fixed)), (max(xs) + 1, max(trunk_fixed)), 8
        sink_inserter = {"name": "bulk-inserter", "position": _pos(max(xs) + 1.5, max(trunk_fixed) + 1.5), "direction": 0}
        sink_chest = {"name": "steel-chest", "position": _pos(max(xs) + 1.5, max(trunk_fixed) + 2.5), "direction": 0}
    else:
        _start, _goal, _conn_dir = (_conn_start_x, max(ys) + 1), (max(trunk_fixed), max(ys) + 1), 4
        sink_inserter = {"name": "bulk-inserter", "position": _pos(max(trunk_fixed) + 1.5, max(ys) + 1.5), "direction": 12}
        sink_chest = {"name": "steel-chest", "position": _pos(max(trunk_fixed) + 2.5, max(ys) + 1.5), "direction": 0}
    from collections import deque as _deque
    _DIR_OF_C = {(1, 0): 4, (-1, 0): 12, (0, 1): 8, (0, -1): 0}
    _prev: dict[tuple[int, int], tuple[int, int] | None] = {_start: None}
    # _start == _goal (connector start retreated to the east trunk):
    # the connector is a single belt; BFS would never terminate.
    _queue: _deque[tuple[int, int]] = _deque([_start]) if _start != _goal and _start not in _conn_blocked else _deque()
    _found = _start == _goal
    while _queue and not _found:
        _cur = _queue.popleft()
        for _step in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            _nxt = (_cur[0] + _step[0], _cur[1] + _step[1])
            if _nxt in _prev or _nxt in _conn_blocked:
                continue
            # Detour only on the sink side of the connector row
            # (y >= max(ys)+1, resp. x >= max(xs)+1). Stepping back over
            # the collector-entry row would land on southbound collector
            # belts whose direction joint_to_items keeps (first-added
            # wins), turning a northbound connector belt into a loop
            # that feeds a belt sending items straight back. Sink-side
            # tiles are free, and a northbound return step there enters
            # a connector belt. (Pitfall AE-4, live (532,-85) repair.)
            if long_x and _nxt[0] < max(xs) + 1:
                continue
            if not long_x and _nxt[1] < max(ys) + 1:
                continue
            # Final step into the goal must run along the connector axis
            # (east for long_x=False, south for long_x=True) so the sink
            # inserter picks from a belt facing the sink.
            if _nxt == _goal and _DIR_OF_C[_step] != _conn_dir:
                continue
            _prev[_nxt] = _cur
            if _nxt == _goal:
                _found = True
                break
            _queue.append(_nxt)
    if _found:
        _path: list[tuple[int, int]] = []
        _node: tuple[int, int] | None = _goal
        while _node is not None:
            _path.append(_node)
            _node = _prev[_node]
        _path.reverse()
        connector = [{"position": _pos(t[0] + 0.5, t[1] + 0.5), "direction": _DIR_OF_C[(_path[i + 1][0] - t[0], _path[i + 1][1] - t[1])]}
                     for i, t in enumerate(_path[:-1])]
        # The goal tile itself needs a belt facing the sink inserter.
        connector.append({"position": _pos(_goal[0] + 0.5, _goal[1] + 0.5), "direction": _conn_dir})
        connector_direction = _conn_dir
    else:
        warnings.append("connector path blocked; falling back to straight row (may have a gap)")
        if long_x:
            connector_tiles = [(max(xs) + 1, fixed) for fixed in range(min(trunk_fixed), max(trunk_fixed) + 1)]
        else:
            connector_tiles = [(fixed, max(ys) + 1) for fixed in range(_conn_start_x, max(trunk_fixed) + 1)]
        connector = [{"position": _pos(tx + 0.5, ty + 0.5), "direction": _conn_dir}
                     for tx, ty in connector_tiles if (tx, ty) not in footprint_tiles]
        connector_direction = _conn_dir
    # BFS collector runs: direction-aware sharing (a shared tile keeps the
    # first run's travel direction; later runs may only leave it aligned).
    # Belts may run through mining-area tiles (only footprints block them --
    # a 5x5 mining area on a 3x3 footprint leaves alley tiles free), but
    # never through a pole tile or another drill's footprint.
    blocked_tiles = footprint_tiles | {(math.floor(p["x"]), math.floor(p["y"])) for p in local_poles}
    blocked_tiles |= {(math.floor(p["x"]), math.floor(p["y"])) for p in (power_plan.get("chain_poles") or [])}
    # Sink inserter/chest tiles: a collector corridor stepping onto the
    # inserter tile (east/south of the connector goal) puts a belt on
    # the inserter's tile; the belt builds first and the inserter ghost
    # is lost, and the connector end loops back into the corridor
    # (live 2026-12-25, (532,-85) sink repair). Never route through
    # either tile.
    blocked_tiles.add(_tile(sink_inserter["position"]))
    blocked_tiles.add(_tile(sink_chest["position"]))
    blocked_tiles |= _return_tiles  # west-trunk U-return: collectors never route here
    connector_return: list[dict[str, Any]] = []
    if not long_x:
        # (min_fixed, conn) south -> east along conn+1 -> north into
        # the connector start (_conn_start_x, conn) from the south.
        connector_return = [
            {"position": _pos(min(trunk_fixed) + 0.5, max(ys) + 1.5), "direction": 8},
            *[{"position": _pos(f + 0.5, max(ys) + 2.5), "direction": 4}
              for f in range(min(trunk_fixed), _conn_start_x)],
            {"position": _pos(_conn_start_x + 0.5, max(ys) + 2.5), "direction": 0},
        ]
    for _hop in (logistics_plan.get("positions") or []):
        _hx, _hy = math.floor(_hop["x"]), math.floor(_hop["y"])
        blocked_tiles |= {(_hx + dx, _hy + dy) for dx in (-1, 0, 1) for dy in (-1, 0, 1)}
    # Trunk-line tiles are east/southbound trunk belts (first-added wins
    # in joint_to_items): a collector run crossing one perpendicularly
    # would have its direction overwritten. A run may ride a trunk line
    # only in the trunk direction (e.g. an output tile sitting on a
    # trunk row feeds the trunk eastbound to the connector); it may
    # never enter or leave a trunk tile any other way.
    _trunk_tiles: set[tuple[int, int]] = set()
    for _line in trunk_lines_detail:
        for _k in range(_line["from"], _line["to"] + 1):
            _trunk_tiles.add((_k, _line["fixed"]) if _line["axis"] == "x" else (_line["fixed"], _k))
    from collections import deque
    _DIR_OF = {(1, 0): 4, (-1, 0): 12, (0, 1): 8, (0, -1): 0}
    _DIR_V = {v: k for k, v in _DIR_OF.items()}
    # committed underground-belt end tiles (routed this attempt): a belt or
    # another UGB end can never share them (codex review P0-2).
    _ug_ends: set[tuple[int, int]] = set()
    claimed: dict[tuple[int, int], int] = {}  # tile -> travel direction
    # Connector row/column coordinate and the feed sides. "near" feeds
    # enter the connector row from the drill side (north / west) and use
    # one lane; "far" feeds enter from the sink side (south / east) and
    # use the other lane. Balancing both sides is what makes a single
    # connector row carry up to belt_throughput instead of lane_capacity
    # (knowledge/belts.md: single-sided feed occupies one transport line).
    _conn_coord = max(xs) + 1 if long_x else max(ys) + 1
    _conn_axis = 0 if long_x else 1
    _connector_tiles = {(math.floor(b["position"]["x"]), math.floor(b["position"]["y"])) for b in connector}
    def _approach_ok(cur: tuple[int, int], nxt: tuple[int, int], feed_side: str) -> bool:
        # Step into a connector target must come from the feed side.
        if feed_side == "near":
            return (cur[0] == nxt[0] - 1) if long_x else (cur[1] == nxt[1] - 1)
        return (cur[0] == nxt[0] + 1) if long_x else (cur[1] == nxt[1] + 1)
    def _trunk_of_tile(tile: tuple[int, int]) -> dict[str, Any] | None:
        for _line in trunk_lines_detail:
            if _line["axis"] == "x" and tile[1] == _line["fixed"] and _line["from"] <= tile[0] <= _line["to"]:
                return _line
            if _line["axis"] == "y" and tile[0] == _line["fixed"] and _line["from"] <= tile[1] <= _line["to"]:
                return _line
        return None
    def _trunk_approach_ok(cur: tuple[int, int], nxt: tuple[int, int], feed_side: str, line: dict[str, Any]) -> bool:
        # Perpendicular entry into a trunk tile. "near" enters from the
        # drill-bbox side (one transport lane); "far" enters from the
        # outside (the other lane). Riding the trunk in trunk_flow is
        # handled by the caller.
        step = (nxt[0] - cur[0], nxt[1] - cur[1])
        if line["axis"] == "x":
            if line["fixed"] < min(ys):  # north trunk: drill side is south
                return step == ((0, -1) if feed_side == "near" else (0, 1))
            return step == ((0, 1) if feed_side == "near" else (0, -1))  # south trunk
        if line["fixed"] < min(xs):  # west trunk: drill side is east
            return step == ((-1, 0) if feed_side == "near" else (1, 0))
        return step == ((1, 0) if feed_side == "near" else (-1, 0))  # east trunk
    def _collector_run(output_tile: tuple[int, int], feed_side: str = "near", trunk_fixed: int | None = None, allow_connector: bool = False) -> dict[str, Any]:
        # Primary targets are trunk-line tiles: collectors feed a trunk
        # from its near or far side, the trunk carries flow to the
        # connector, and the connector gathers trunk ends. (Targeting
        # the connector row directly left both trunk lines dead and
        # piled every side-entry onto one lane -- live 2026-12-25.)
        # Connector-row entry is only a fallback.
        if trunk_fixed is not None:
            _line = next((ln for ln in trunk_lines_detail if ln["fixed"] == trunk_fixed), None)
            if _line is None:
                return {"run": [], "connected": False, "direction": None, "feed_side": feed_side, "entry_tile": None}
            targets = {((_k, _line["fixed"]) if _line["axis"] == "x" else (_line["fixed"], _k)) for _k in range(_line["from"], _line["to"] + 1)}
        elif allow_connector:
            targets = {(max(xs) + 1, ty) for ty in range(min(ys) - 2, max(ys) + 3)} if long_x else {(tx, max(ys) + 1) for tx in range(min(xs) - 2, max(xs) + 3)}
        else:
            return {"run": [], "connected": False, "direction": None, "feed_side": feed_side, "entry_tile": None}
        targets -= blocked_tiles
        if allow_connector:
            targets &= _connector_tiles
        _lo_x, _hi_x = min(xs) - 4, max(xs) + 4
        _lo_y, _hi_y = min(ys) - 4, max(ys) + 4
        prev: dict[tuple[int, int], tuple[int, int] | None] = {output_tile: None}
        queue: deque[tuple[int, int]] = deque([output_tile])
        found: tuple[int, int] | None = None
        while queue and found is None:
            cur = queue.popleft()
            for step in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                nxt = (cur[0] + step[0], cur[1] + step[1])
                if not (_lo_x <= nxt[0] <= _hi_x and _lo_y <= nxt[1] <= _hi_y):
                    continue
                if cur in _trunk_tiles and _DIR_OF[step] != trunk_flow:
                    continue
                if cur in claimed and claimed[cur] != _DIR_OF[step] and not _relax["on"]:
                    continue
                if nxt in prev or nxt in blocked_tiles:
                    continue
                if nxt in _trunk_tiles:
                    # Trunk tiles are targets only: enter perpendicularly
                    # with the correct feed side, or ride in trunk_flow.
                    # Never route through a trunk tile as an intermediate.
                    if nxt in targets and (_DIR_OF[step] == trunk_flow or _trunk_approach_ok(cur, nxt, feed_side, _trunk_of_tile(nxt))):
                        prev[nxt] = cur
                        found = nxt
                    continue
                if nxt in targets:
                    if allow_connector and _approach_ok(cur, nxt, feed_side):
                        prev[nxt] = cur
                        found = nxt
                    continue
                if nxt in _connector_tiles:
                    continue
                prev[nxt] = cur
                queue.append(nxt)
            if found is not None:
                break
        if found is None:
            return {"run": [], "connected": False, "direction": None, "feed_side": feed_side, "entry_tile": None}
        path: list[tuple[int, int]] = []
        node: tuple[int, int] | None = found
        while node is not None:
            path.append(node)
            node = prev[node]
        path.reverse()
        run = []
        for i, tile in enumerate(path[:-1]):
            direction = _DIR_OF[(path[i + 1][0] - tile[0], path[i + 1][1] - tile[1])]
            claimed.setdefault(tile, direction)
            run.append({"position": _pos(tile[0] + 0.5, tile[1] + 0.5), "direction": direction})
        return {"run": run, "connected": True, "direction": run[0]["direction"] if run else trunk_flow,
                "feed_side": feed_side, "entry_tile": found, "entry_trunk_fixed": _trunk_of_tile(found)["fixed"] if _trunk_of_tile(found) else None}
    # Route nearest-first, balancing load across trunk lines and across
    # near/far entry lanes. Results are returned in the original drill order.
    # Entry-port routing (P1): precompute physical entry ports per trunk
    # line, search all ports in an expanding local window, score the
    # candidates, and only then commit (claim) the best one. Search and
    # commit are separate: a first BFS hit no longer freezes a corridor
    # for every later run. The recorded feed_side/entry_kind is derived
    # from the ACTUAL last step into the trunk -- never from a requested
    # side (axial entries used to be recorded as near/far and counted
    # into a lane they never fed). One physical access edge per
    # (entry_tile, entry_kind): a tile may take one near and one far
    # entry, but never two of the same kind.
    end_coord = max(xs) + 1 if long_x else max(ys) + 1
    # Route edge-first: drills nearest a trunk line take short runs and
    # claim little corridor; interior drills route last through still-free
    # space. Connector-end-first order let southern runs claim long
    # northbound corridors and seal interior drills in (live 2026-12-26:
    # 19/44 collectors unreachable, BFS reachable set collapsed to ~20
    # tiles behind one-way claimed corridors).
    def _trunk_dist(i: int) -> int:
        t = _tile(outputs[i])
        return min(
            abs(t[1] - ln["fixed"]) if ln["axis"] == "x" else abs(t[0] - ln["fixed"])
            for ln in trunk_lines_detail
        )
    order = sorted(range(len(drills)), key=lambda i: (_trunk_dist(i), abs(_tile(outputs[i])[0 if long_x else 1] - end_coord)))
    _by_idx: dict[int, dict[str, Any]] = {}
    _trunk_load: dict[int, float] = {ln["fixed"]: 0.0 for ln in trunk_lines_detail}
    _lane_load: dict[int, dict[str, float]] = {ln["fixed"]: {"near": 0.0, "far": 0.0} for ln in trunk_lines_detail}
    _entry_used: set[tuple[tuple[int, int], str]] = set()
    def _on_line(tile: tuple[int, int], line: dict[str, Any]) -> bool:
        if line["axis"] == "x":
            return tile[1] == line["fixed"] and line["from"] <= tile[0] <= line["to"]
        return tile[0] == line["fixed"] and line["from"] <= tile[1] <= line["to"]
    def _entry_kind(cur: tuple[int, int], nxt: tuple[int, int], line: dict[str, Any]) -> str | None:
        # Classify the actual last step into a trunk tile: riding in
        # trunk_flow is "axial", perpendicular steps are near/far by
        # geometry (never by request).
        step = (nxt[0] - cur[0], nxt[1] - cur[1])
        if _DIR_OF[step] == trunk_flow:
            return "axial"
        if _trunk_approach_ok(cur, nxt, "near", line):
            return "near"
        if _trunk_approach_ok(cur, nxt, "far", line):
            return "far"
        return None
    _relax = {"on": False}  # Pass A: ignore one-way claimed directions
    def _search_line(output_tile: tuple[int, int], line: dict[str, Any], window: int, kind: str) -> list[dict[str, Any]]:
        # BFS over the free area; trunk tiles are terminal entry ports
        # only. Search per entry kind (near/far/axial): a tile's first
        # arrival is usually the short near approach, which would hide
        # the longer far approach entirely. Returns one candidate per
        # reached entry tile for this kind (first arrival = shortest).
        along = output_tile[1] if line["axis"] == "y" else output_tile[0]
        targets: set[tuple[int, int]] = set()
        for k in range(line["from"], line["to"] + 1):
            if abs(k - along) > window:
                continue
            tile = (k, line["fixed"]) if line["axis"] == "x" else (line["fixed"], k)
            if tile not in blocked_tiles:
                targets.add(tile)
        if not targets:
            return []
        _lo_x, _hi_x = min(xs) - 4, max(xs) + 4
        _lo_y, _hi_y = min(ys) - 4, max(ys) + 4
        # Dijkstra, not BFS: stepping onto an unclaimed tile costs 1,
        # onto an already-claimed tile costs 4 -- runs prefer fresh
        # corridors and only reuse a claimed (one-way) corridor when
        # detouring is worse. Pure shortest-path BFS cut straight
        # through the interior and sealed later drills in (live
        # 2026-12-26). Claimed tiles are still one-way: leaving one
        # is only allowed in its claimed direction.
        _dist: dict[tuple[int, int], float] = {output_tile: 0.0}
        prev: dict[tuple[int, int], tuple[int, int] | None] = {output_tile: None}
        heap: list[tuple[float, tuple[int, int]]] = [(0.0, output_tile)]
        found: dict[tuple[int, int], str] = {}
        _finalized: set[tuple[int, int]] = set()
        while heap:
            _cost, cur = heapq.heappop(heap)
            if cur in _finalized or _cost > _dist.get(cur, math.inf):
                continue
            _finalized.add(cur)
            for step in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                nxt = (cur[0] + step[0], cur[1] + step[1])
                if not (_lo_x <= nxt[0] <= _hi_x and _lo_y <= nxt[1] <= _hi_y):
                    continue
                if cur in _trunk_tiles and _DIR_OF[step] != trunk_flow:
                    continue
                if cur in claimed and claimed[cur] != _DIR_OF[step] and not _relax["on"]:
                    continue
                # Underground jump: ONLY over a tile that is an actual
                # obstacle for a surface belt (blocked tile, trunk tile,
                # or tile claimed against our direction). Crossing free or
                # same-direction-claimed tiles with a UGB is pointless and
                # produced 19 empty-midpoint jumps (codex review P0-1).
                if (not os.environ.get("JOINT_NO_UNDERGROUND")
                        and (nxt in blocked_tiles or nxt in _trunk_tiles
                             or (nxt in claimed and claimed[nxt] != _DIR_OF[step]))):
                    _nxt2 = (cur[0] + 2 * step[0], cur[1] + 2 * step[1])
                    if (_lo_x <= _nxt2[0] <= _hi_x and _lo_y <= _nxt2[1] <= _hi_y
                            and _nxt2 not in blocked_tiles and _nxt2 not in _trunk_tiles
                            and _nxt2 not in _connector_tiles and _nxt2 not in claimed
                            and nxt not in footprint_tiles):
                        _jcost = _cost + 3.5
                        if _jcost < _dist.get(_nxt2, math.inf):
                            _dist[_nxt2] = _jcost
                            prev[_nxt2] = cur
                            heapq.heappush(heap, (_jcost, _nxt2))
                if nxt in _ug_ends:
                    continue  # surface belt cannot share a committed UGB end tile
                if nxt in blocked_tiles:
                    continue
                if nxt in _trunk_tiles:
                    if nxt in targets and _on_line(nxt, line):
                        if _entry_kind(cur, nxt, line) == kind and (nxt, kind) not in _entry_used:
                            if nxt not in found:
                                prev[nxt] = cur
                                found[nxt] = kind
                    continue
                if nxt in _connector_tiles:
                    continue
                if _relax["on"]:
                    # Pass A: prefer merging into a claimed corridor in
                    # the SAME travel direction (cost 1), fresh tiles
                    # cost 2, crossing a corridor against its flow costs
                    # 10 -- runs share alleys instead of cutting fresh
                    # paths that later runs must cross.
                    if nxt in claimed:
                        _ncost = _cost + (1.0 if claimed[nxt] == _DIR_OF[step] else 10.0)
                    else:
                        _ncost = _cost + 2.0
                else:
                    _ncost = _cost + (4.0 if nxt in claimed else 1.0)
                if _ncost < _dist.get(nxt, math.inf):
                    _dist[nxt] = _ncost
                    prev[nxt] = cur
                    heapq.heappush(heap, (_ncost, nxt))
        results: list[dict[str, Any]] = []
        for entry_tile, kind in found.items():
            path: list[tuple[int, int]] = []
            node: tuple[int, int] | None = entry_tile
            while node is not None:
                path.append(node)
                node = prev[node]
            path.reverse()
            results.append({"entry_tile": entry_tile, "entry_kind": kind, "path": path, "line": line})
        if not found and os.environ.get("JOINT_DEBUG") and window == 1_000_000 and kind == "near":
            _nb = []
            for _s in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                _n = (output_tile[0] + _s[0], output_tile[1] + _s[1])
                _nb.append((_n, "blocked" if _n in blocked_tiles else ("claimed" if _n in claimed else "free")))
            print(f"DEBUG bfs line={line['fixed']} kind={kind} start={output_tile} reachable={len(prev)} nbrs={_nb} bounds=({ _lo_x},{_lo_y})-({_hi_x},{_hi_y})", flush=True)
        return results
    def _alley_route(output_tile: tuple[int, int]) -> dict[str, Any] | None:
        # Structural routing: phase 0 travels ALONG the trunk axis
        # (toward the connector end), phase 1 turns toward the nearest
        # trunk line and rides straight in. Every run in an alley flows
        # the same way (along-flow in phase 0, trunk-ward in phase 1),
        # so runs never cross in opposite directions -- the conflict
        # class that sealed greedy one-way claiming (live 2026-12-26).
        # Poles in a 2-wide alley are dodged by a 1-tile sideways shift.
        # All entries are "near" (from the drill side); lane load stays
        # under capacity because near-lane peak = total output <= lane
        # capacity is checked in throughput accounting.
        _lines = sorted(
            trunk_lines_detail,
            key=lambda ln: abs((output_tile[1] if ln["axis"] == "y" else output_tile[0]) - ln["fixed"]),
        )
        if not _lines:
            return None
        line = _lines[0]
        _along_idx = 1 if line["axis"] == "y" else 0
        _perp_idx = 1 - _along_idx
        _fixed = line["fixed"]
        # drill side of the trunk: west/north trunk -> drill side is +perp
        _drill_side = 1 if (_fixed < (min(xs) if line["axis"] == "y" else min(ys))) else -1
        _lo = (min(xs) - 4, min(ys) - 4)
        _hi = (max(xs) + 4, max(ys) + 4)
        # state: (tile, phase); phase 0 = along leg, phase 1 = trunk-ward leg
        _start = (output_tile, 0)
        _dist: dict[tuple[tuple[int, int], int], float] = {_start: 0.0}
        _prev: dict[tuple[tuple[int, int], int], tuple[tuple[int, int], int] | None] = {_start: None}
        _heap: list[tuple[float, tuple[tuple[int, int], int]]] = [(0.0, _start)]
        _done: set[tuple[tuple[int, int], int]] = set()
        _goal_state: tuple[tuple[int, int], int] | None = None
        while _heap:
            _cost, (cur, phase) = heapq.heappop(_heap)
            if (cur, phase) in _done or _cost > _dist.get((cur, phase), math.inf):
                continue
            _done.add((cur, phase))
            # Goal check: phase 1 tile adjacent to a trunk tile on the
            # drill side, entry unused.
            if phase == 1:
                if cur[_perp_idx] == _fixed + _drill_side:
                    _goal = list(cur)
                    _goal[_perp_idx] = _fixed
                    if line["from"] <= _goal[_along_idx] <= line["to"] and tuple(_goal) not in blocked_tiles:
                        if (tuple(_goal), "near") not in _entry_used:
                            _goal_state = (cur, phase)
                            break
            # transitions
            _steps: list[tuple[int, int, int, float]] = []
            if phase == 0:
                _steps = [(1, 0, 0, 1.0), (-1, 0, 0, 2.0), (0, -_drill_side, 1, 2.0), (0, _drill_side, 0, 3.0)]
            else:
                _steps = [(0, -_drill_side, 1, 1.0), (1, 0, 1, 3.0), (-1, 0, 1, 3.0), (0, _drill_side, 1, 4.0)]
            for _da, _dp, _np, _w in _steps:
                nxt = list(cur)
                nxt[_along_idx] += _da
                nxt[_perp_idx] += _dp
                nxt_t = tuple(nxt)
                if not (_lo[0] <= nxt_t[0] <= _hi[0] and _lo[1] <= nxt_t[1] <= _hi[1]):
                    continue
                if nxt_t in blocked_tiles or nxt_t in _trunk_tiles or nxt_t in _connector_tiles:
                    continue
                _nc = _cost + _w
                if _nc < _dist.get((nxt_t, _np), math.inf):
                    _dist[(nxt_t, _np)] = _nc
                    _prev[(nxt_t, _np)] = (cur, phase)
                    heapq.heappush(_heap, (_nc, (nxt_t, _np)))
        if _goal_state is None:
            return None
        # reconstruct path of tiles from output to the entry-adjacent tile
        path: list[tuple[int, int]] = []
        node: tuple[tuple[int, int], int] | None = _goal_state
        while node is not None:
            path.append(node[0])
            node = _prev[node]
        path.reverse()
        _entry = list(path[-1])
        _entry[_perp_idx] = _fixed
        path.append(tuple(_entry))
        return {"entry_tile": tuple(_entry), "entry_kind": "near", "path": path, "line": line}
    def _score_candidate(cand: dict[str, Any]) -> float:
        line = cand["line"]
        kind = cand["entry_kind"]
        lane_now = max(_lane_load[line["fixed"]].values()) if kind == "axial" else _lane_load[line["fixed"]][kind]
        score = float(len(cand["path"]))
        if lane_capacity:
            # Lane balance dominates over a few tiles of path length:
            # a near-only plan saturates one lane of every trunk.
            score += 25.0 * ((lane_now + output_rate_per_drill) / lane_capacity)
            score += 4.0 * ((_trunk_load[line["fixed"]] + output_rate_per_drill) / (2.0 * lane_capacity))
        if cand["entry_tile"][1 if line["axis"] == "y" else 0] == line["from"]:
            score += 1.0  # trunk head: pileup risk, prefer distributed entries
        return score
    def _validate_jump_path(_path: list[tuple[int, int]]) -> tuple[bool, str]:
        """Crossing contract on the raw path: every jump needs a straight
        surface feed into its entry and a straight surface discharge out
        of its exit (no consecutive jumps, no turn at either end)."""
        for i in range(len(_path) - 1):
            tile, nxt = _path[i], _path[i + 1]
            dx, dy = nxt[0] - tile[0], nxt[1] - tile[1]
            if abs(dx) != 2 and abs(dy) != 2:
                continue
            dvec = (dx // 2, dy // 2)
            if i > 0:
                pdx, pdy = tile[0] - _path[i - 1][0], tile[1] - _path[i - 1][1]
                if abs(pdx) == 2 or abs(pdy) == 2:
                    return False, "consecutive jump entry"
                if (pdx, pdy) != dvec:
                    return False, "jump entry not fed straight from behind"
            if i + 2 >= len(_path):
                return False, "jump exit without discharge"
            ndx, ndy = _path[i + 2][0] - nxt[0], _path[i + 2][1] - nxt[1]
            if abs(ndx) == 2 or abs(ndy) == 2:
                return False, "consecutive jump exit"
            if (ndx, ndy) != dvec:
                return False, "jump exit turns before discharge"
            # the discharge tile's belt must flow straight through in d:
            # a belt turning there would receive the UGB output from its
            # SIDE, which Factorio belts do not carry (live 2026-12-26).
            if i + 3 < len(_path):
                tdx, tdy = _path[i + 3][0] - _path[i + 2][0], _path[i + 3][1] - _path[i + 2][1]
                if (tdx, tdy) != dvec:
                    return False, "discharge tile turns before accepting flow"
            if tile in _ug_ends or nxt in _ug_ends:
                return False, "jump endpoint on committed underground end"
        return True, ""

    def _commit_candidate(cand: dict[str, Any]) -> list[dict[str, Any]] | None:
        _ok, _why = _validate_jump_path(cand["path"])
        if not _ok:
            return None
        run = []
        _path = cand["path"]
        i = 0
        while i < len(_path) - 1:
            tile = _path[i]
            nxt = _path[i + 1]
            _delta = (nxt[0] - tile[0], nxt[1] - tile[1])
            if abs(_delta[0]) == 2 or abs(_delta[1]) == 2:
                # Underground jump: entry at tile, exit at nxt; the
                # crossed intermediate tile is not in the run.
                _d = _DIR_OF[(_delta[0] // 2, _delta[1] // 2)]
                claimed.setdefault(tile, _d)
                claimed.setdefault(nxt, _d)
                _ug_ends.add(tile)
                _ug_ends.add(nxt)
                run.append({"position": _pos(tile[0] + 0.5, tile[1] + 0.5), "direction": _d, "underground": "entry"})
                run.append({"position": _pos(nxt[0] + 0.5, nxt[1] + 0.5), "direction": _d, "underground": "exit"})
                i += 2
            else:
                direction = _DIR_OF[_delta]
                claimed.setdefault(tile, direction)
                run.append({"position": _pos(tile[0] + 0.5, tile[1] + 0.5), "direction": direction})
                i += 1
        _entry_used.add((cand["entry_tile"], cand["entry_kind"]))
        _trunk_load[cand["line"]["fixed"]] += output_rate_per_drill
        if cand["entry_kind"] in ("near", "far"):
            _lane_load[cand["line"]["fixed"]][cand["entry_kind"]] += output_rate_per_drill
        else:  # axial: lane unknown, count conservatively into both lanes
            for _s in ("near", "far"):
                _lane_load[cand["line"]["fixed"]][_s] += output_rate_per_drill
        return run
    # Multi-attempt greedy routing: sequential one-way claiming seals
    # interior drills under any single order (live 2026-12-26: 19/44
    # unreachable under connector-end-first, 13/44 under edge-first).
    # Try several deterministic orders and keep the attempt with the
    # most connected collectors (ties: shorter total runs). Ignoring
    # claimed directions reaches 44/44, so the free space is fine --
    # the greedy order is what needs the search.
    import random as _random
    _idx_all = list(range(len(drills)))
    _end_key = lambda i: abs(_tile(outputs[i])[0 if long_x else 1] - end_coord)
    _attempt_orders = [
        sorted(_idx_all, key=lambda i: (_trunk_dist(i), _end_key(i))),
        sorted(_idx_all, key=_end_key),
        sorted(_idx_all, key=lambda i: (-_trunk_dist(i), _end_key(i))),
        sorted(_idx_all, key=lambda i: (
            sum(1 for _s in ((1, 0), (-1, 0), (0, 1), (0, -1))
                if (_tile(outputs[i])[0] + _s[0], _tile(outputs[i])[1] + _s[1]) not in blocked_tiles),
            _trunk_dist(i))),
    ]
    for _seed in range(int(os.environ.get("JOINT_SHUFFLES", "6"))):
        _shuf = list(_idx_all)
        _random.Random(20261226 + _seed).shuffle(_shuf)
        _attempt_orders.append(_shuf)
    def _route_one(i: int) -> tuple[dict[str, Any], str | None]:
        warn: str | None = None
        best: dict[str, Any] | None = None
        _dbg: dict[int, dict[tuple[int, str], int]] = {}
        for window in (5, 10, 20, 1_000_000):
            cands: list[dict[str, Any]] = []
            _win_dbg: dict[tuple[int, str], int] = {}
            for _ln in trunk_lines_detail:
                for _kind in ("near", "far", "axial"):
                    _got = _search_line(_tile(outputs[i]), _ln, window, _kind)
                    _win_dbg[(_ln["fixed"], _kind)] = len(_got)
                    cands.extend(_got)
            _dbg[window] = _win_dbg
            if cands:
                best = sorted(cands, key=_score_candidate)
                break
        if best is None and os.environ.get("JOINT_DEBUG"):
            print(f"DEBUG no-entry drill#{i} out={outputs[i]} tile={_tile(outputs[i])} windows={_dbg} claimed={len(claimed)} blocked={len(blocked_tiles)}", flush=True)
        run = None
        if best is not None:
            for _c in best:
                run = _commit_candidate(_c)
                if run is not None:
                    best = _c
                    break
            if run is None:
                warn = "all trunk candidates rejected by crossing contract; falling back to connector"
        if run is not None:
            run_info = {"run": run, "connected": True,
                        "direction": run[0]["direction"] if run else trunk_flow,
                        "feed_side": best["entry_kind"], "entry_kind": best["entry_kind"],
                        "entry_tile": best["entry_tile"], "entry_trunk_fixed": best["line"]["fixed"]}
        if run is None:
            # Fallback: direct connector-row entry. Record the actual
            # approach side from the last belt step, not the request.
            run_info = _collector_run(_tile(outputs[i]), "near", allow_connector=True)
            if not run_info["connected"]:
                run_info = _collector_run(_tile(outputs[i]), "far", allow_connector=True)
            if os.environ.get("JOINT_DEBUG"):
                print(f"DEBUG fallback drill#{i} out={outputs[i]} connected={run_info['connected']} entry={run_info.get('entry_tile')}", flush=True)
            if run_info["connected"] and run_info["run"]:
                _last = (math.floor(run_info["run"][-1]["position"]["x"]),
                         math.floor(run_info["run"][-1]["position"]["y"]))
                _actual = "near" if _approach_ok(_last, run_info["entry_tile"], "near") else "far"
                run_info["feed_side"] = _actual
                run_info["entry_kind"] = f"connector_{_actual}"
            else:
                run_info["entry_kind"] = None
        if not run_info["connected"]:
            warn = f"collector for drill at {outputs[i]} has no route to a trunk; single output belt only"
        return run_info, warn
    def _collector_dict(i: int, run_info: dict[str, Any]) -> dict[str, Any]:
        return {
            "output": outputs[i], "drill_direction": drills[i].get("direction"),
            "run": run_info["run"],
            "direction": run_info["direction"] if run_info["connected"] else drills[i].get("direction"),
            "connected": run_info["connected"],
            "feed_side": run_info.get("feed_side"),
            "entry_kind": run_info.get("entry_kind"),
            "entry_tile": run_info.get("entry_tile"),
            "entry_trunk_fixed": run_info.get("entry_trunk_fixed"),
        }
    def _route_attempt(order: list[int]) -> tuple[list[dict[str, Any]], list[str]]:
        # Pass A: relax one-way claiming -- every drill routes on free
        # space alone (44/44 reachable offline). Corridor directions are
        # then decided globally by majority vote, not first-come, and
        # only minority-direction runs are re-routed. Single-order
        # greedy claiming sealed 13-19/44 interior drills instead.
        claimed.clear()
        _ug_ends.clear()
        _entry_used.clear()
        _lane_load.clear()
        _lane_load.update({ln["fixed"]: {"near": 0.0, "far": 0.0} for ln in trunk_lines_detail})
        _trunk_load.clear()
        _trunk_load.update({ln["fixed"]: 0.0 for ln in trunk_lines_detail})
        # Strict one-way claiming by default (direction conflicts are
        # impossible by construction); underground jumps are the escape
        # hatch for sealed runs. JOINT_RELAX_PASS=1 opts into the old
        # relaxed cost model. Measured 2026-12-26: strict 1 conflict vs
        # relaxed 7 on the (532,-85) fixture.
        _relax["on"] = bool(os.environ.get("JOINT_RELAX_PASS"))
        _by_idx: dict[int, dict[str, Any]] = {}
        _warns: list[str] = []
        for i in order:
            run_info, warn = _route_one(i)
            if warn:
                _warns.append(warn)
            _by_idx[i] = _collector_dict(i, run_info)
        _relax["on"] = False
        # Repair phase: hard Pass A (strict one-way claiming + underground
        # jumps) leaves a few sealed runs and rare direction conflicts.
        # Reroute exactly those with the relaxed cost model (crossings cost
        # 10, underground jumps 3.5) while existing corridors stay locked
        # to their majority direction; _resolve_conflicts then converts the
        # remaining single-tile crossings underground.
        from collections import Counter as _Counter
        def _majority_dirs() -> dict[tuple[int, int], int]:
            _votes: dict[tuple[int, int], _Counter] = {}
            for _j in order:
                for _b in _by_idx[_j]["run"]:
                    _votes.setdefault((math.floor(_b["position"]["x"]), math.floor(_b["position"]["y"])), _Counter())[_b["direction"]] += 1
            return {t: v.most_common(1)[0][0] for t, v in _votes.items()}
        def _is_bad(c: dict[str, Any]) -> bool:
            if not c["connected"]:
                return True
            _maj = _majority_dirs()
            return any(_maj.get((math.floor(b["position"]["x"]), math.floor(b["position"]["y"]))) != b["direction"]
                       for b in c["run"])
        _relax["on"] = True
        _repaired = 0
        for _round in range(0 if os.environ.get("JOINT_NO_REPAIR") else 3):
            claimed.clear()
            claimed.update(_majority_dirs())
            _round_repaired = 0
            for _j in order:
                if not _is_bad(_by_idx[_j]):
                    continue
                # codex P0-3: a reroute must RELEASE the old run's
                # reservations (claims, entry slot, lane/trunk load, ug
                # ends) first, and restore them if the reroute fails.
                _old = _by_idx[_j]
                _snap = []
                for _b in _old["run"]:
                    _k = (math.floor(_b["position"]["x"]), math.floor(_b["position"]["y"]))
                    _snap.append((_k, claimed.get(_k), _b))
                for _k, _v, _b in _snap:
                    if _v == _b["direction"]:
                        claimed.pop(_k, None)
                _old_entry = (_old.get("entry_tile"), _old.get("entry_kind"))
                _entry_used.discard(_old_entry)
                _tf = _old.get("entry_trunk_fixed")
                _ok_kind = _old.get("entry_kind")
                if _tf is not None:
                    _trunk_load[_tf] -= output_rate_per_drill
                    if _ok_kind in ("near", "far"):
                        _lane_load[_tf][_ok_kind] -= output_rate_per_drill
                    elif _ok_kind is not None:
                        _lane_load[_tf]["near"] -= output_rate_per_drill
                        _lane_load[_tf]["far"] -= output_rate_per_drill
                _old_ug = {(math.floor(_b["position"]["x"]), math.floor(_b["position"]["y"]))
                           for _b in _old["run"] if _b.get("underground")}
                for _k in _old_ug:
                    _ug_ends.discard(_k)
                run_info, _warn = _route_one(_j)
                if run_info["connected"]:
                    _round_repaired += 1
                    _by_idx[_j] = _collector_dict(_j, run_info)
                else:
                    for _k, _v, _b in _snap:
                        if _v == _b["direction"] and _k not in claimed:
                            claimed[_k] = _v
                    _entry_used.add(_old_entry)
                    if _tf is not None:
                        _trunk_load[_tf] += output_rate_per_drill
                        if _ok_kind in ("near", "far"):
                            _lane_load[_tf][_ok_kind] += output_rate_per_drill
                        elif _ok_kind is not None:
                            _lane_load[_tf]["near"] += output_rate_per_drill
                            _lane_load[_tf]["far"] += output_rate_per_drill
                    for _k in _old_ug:
                        _ug_ends.add(_k)
                    if _warn:
                        _warns.append(_warn)
            _repaired += _round_repaired
            if _round_repaired == 0:
                break
        _relax["on"] = False
        if os.environ.get("JOINT_DEBUG"):
            print(f"DEBUG repair: remaining_bad={sum(1 for _j in order if _is_bad(_by_idx[_j]))} repaired={_repaired}", flush=True)
        return [_by_idx[i] for i in range(len(drills))], _warns
    _best: tuple[tuple[int, int, int], list[dict[str, Any]], list[str]] | None = None
    for _attempt_order in _attempt_orders:
        _cols, _warns = _route_attempt(_attempt_order)
        from collections import Counter as _Counter2
        _votes: dict[tuple[float, float], _Counter2] = {}
        for _c in _cols:
            for _b in _c["run"]:
                _votes.setdefault((_b["position"]["x"], _b["position"]["y"]), _Counter2())[_b["direction"]] += 1
        _maj = {t: v.most_common(1)[0][0] for t, v in _votes.items()}
        _clean = sum(1 for _c in _cols if all(
            _maj.get((_b["position"]["x"], _b["position"]["y"])) == _b["direction"]
            for _b in _c["run"]))
        _key = (sum(1 for c in _cols if c["connected"]), _clean, -sum(len(c["run"]) for c in _cols))
        if os.environ.get("JOINT_DEBUG"):
            print(f"DEBUG attempt connected={_key[0]} clean={_key[1]} run_len={-_key[2]}", flush=True)
        if _best is None or _key > _best[0]:
            _best = (_key, _cols, _warns)
    collectors = _best[1]
    warnings.extend(_best[2])
    # Conflict resolution: where two runs cross a tile in different
    # directions, convert the minority run's crossing into an
    # underground-belt pair (entry at the tile before, exit at the tile
    # after, passing under the conflict tile). The majority run keeps
    # the plain belt. Unconvertible conflicts stay and verify flags
    # them honestly. (Greedy one-way claiming sealed interior drills;
    # relaxed routing + underground crossings resolves the crossings.)
    def _resolve_conflicts(cols: list[dict[str, Any]]) -> None:
        if os.environ.get("JOINT_NO_UNDERGROUND"):
            return

        def _tile_of(b: dict[str, Any]) -> tuple[int, int]:
            return (math.floor(b["position"]["x"]), math.floor(b["position"]["y"]))
        for _pass in range(6):
            _ug_end_tiles = {
                (math.floor(b["position"]["x"]), math.floor(b["position"]["y"]))
                for c in cols for b in c.get("run") or [] if b.get("underground")
            }
            # tile -> {direction: [collector indices]}
            _uses: dict[tuple[int, int], dict[int, list[int]]] = {}
            for _ci, _c in enumerate(cols):
                for _b in _c.get("run") or []:
                    _uses.setdefault(_tile_of(_b), {}).setdefault(_b["direction"], []).append(_ci)
            _conflicts = {t: d for t, d in _uses.items() if len(d) > 1}
            if not _conflicts:
                return
            _converted = False
            for _t, _dirs in list(_conflicts.items()):
                _maj_dir = max(_dirs, key=lambda d: len(_dirs[d]))
                for _ci in [ci for d, cis in _dirs.items() if d != _maj_dir for ci in cis]:
                    _run = cols[_ci].get("run") or []
                    _k = next((k for k, b in enumerate(_run) if _tile_of(b) == _t), None)
                    if _k is None or _k == 0 or _k == len(_run) - 1:
                        continue
                    _a, _b = _run[_k - 1], _run[_k + 1]
                    if _a.get("underground") or _b.get("underground"):
                        continue
                    if _tile_of(_a) in claimed and claimed[_tile_of(_a)] != _a["direction"]:
                        continue
                    if _tile_of(_b) in claimed and claimed[_tile_of(_b)] != _b["direction"]:
                        continue
                    # A tile can host only ONE underground-belt end: if it is
                    # already an end of any run's jump, converting here would
                    # dedupe into an orphan pair (live 2026-12-26).
                    if _tile_of(_a) in _ug_end_tiles or _tile_of(_b) in _ug_end_tiles:
                        continue
                    if _tile_of(_a) in _conflicts or _tile_of(_b) in _conflicts:
                        continue
                    # A/B may be shared with SAME-direction runs only:
                    # joint_to_items places undergrounds first, and a
                    # collinear same-direction neighbour rides this
                    # underground (its belt tile is subsumed). A
                    # different-direction user would break at A/B.
                    _ok = True
                    for _ab in (_a, _b):
                        for _d, _cis in _uses.get(_tile_of(_ab), {}).items():
                            if _d != _ab["direction"] and any(ci != _ci for ci in _cis):
                                _ok = False
                    if not _ok:
                        continue
                    # codex P0-4: only convert when the minority run can
                    # feed A straight and continue from B straight; an
                    # invalid conversion fabricates an un-dischargeable
                    # exit (caught live 2026-12-26 by post-resolve check).
                    _dv = _DIR_V.get(_run[_k]["direction"])
                    if _dv is None:
                        continue
                    _prev_ok = _k == 0 or (
                        not _run[_k - 1].get("underground")
                        and _run[_k - 1]["direction"] == _run[_k]["direction"])
                    _next_ok = _k + 2 < len(_run) and (
                        not _run[_k + 2].get("underground")
                        and _run[_k + 2]["direction"] == _run[_k]["direction"])
                    if not (_prev_ok and _next_ok):
                        continue
                    _a["underground"] = "entry"
                    del _run[_k]
                    _run[_k]["underground"] = "exit"
                    _converted = True
            if not _converted:
                return
    _resolve_conflicts(collectors)

    # codex P0-4: after conflict conversion, re-validate every emitted
    # underground pair (straight surface feed + discharge, unique ends,
    # off trunk/blocked/connector tiles). Invalid runs are marked
    # disconnected so no stage can approve them downstream.
    def _validate_run_ug_pairs(run: list[dict[str, Any]], output_tile: dict[str, Any] | tuple[int, int],
                               drill_direction: int | None = None) -> list[str]:
        probs: list[str] = []
        items = run or []
        # Round-2 advisor P1: output_tile arrived as a {x,y} DICT here while
        # the feed check compared (x, y) TUPLES -- the comparison always
        # failed and rejected valid first-tile feeds for the wrong reason.
        # Normalize once, use floor tiles everywhere.
        if isinstance(output_tile, dict):
            output_tile = (math.floor(output_tile["x"]), math.floor(output_tile["y"]))
        else:
            output_tile = (math.floor(output_tile[0]), math.floor(output_tile[1]))
        end_tiles: set[tuple[int, int]] = set()
        for idx, b in enumerate(items):
            ug = b.get("underground")
            if not ug:
                continue
            dv = _DIR_V.get(b["direction"])
            if dv is None:
                probs.append("bad-direction")
                continue
            if ug == "entry":
                pk = (b["position"]["x"] + 2 * dv[0], b["position"]["y"] + 2 * dv[1])
                mate = next((x for x in items
                             if x["position"]["x"] == pk[0] and x["position"]["y"] == pk[1]), None)
                if mate is None or mate.get("underground") != "exit" or mate["direction"] != b["direction"]:
                    probs.append("unpaired-entry")
                    continue
                if idx == 0:
                    # Round-2 advisor P1: normalize coordinates (the old
                    # code compared an (x, y) tuple against the {x,y} dict
                    # and ALWAYS failed). Direction equality is NOT the
                    # criterion: belts/UGBs accept the drill's push onto
                    # their tile regardless of facing (side-loadable), so
                    # requiring drill_direction == entry direction rejected
                    # valid geometry (8 fixture regressions).
                    fed = (math.floor(b["position"]["x"]), math.floor(b["position"]["y"])) == output_tile
                else:
                    prevb = items[idx - 1]
                    fed = (not prevb.get("underground")
                           and (math.floor(prevb["position"]["x"]), math.floor(prevb["position"]["y"]))
                               == (math.floor(b["position"]["x"]) - dv[0], math.floor(b["position"]["y"]) - dv[1])
                           and prevb["direction"] == b["direction"])
                if not fed:
                    probs.append("entry-without-straight-feed")
                eidx = items.index(mate)
                if eidx + 1 >= len(items):
                    probs.append("exit-without-discharge")
                else:
                    nb = items[eidx + 1]
                    if (nb.get("underground")
                            or nb["position"]["x"] != mate["position"]["x"] + dv[0]
                            or nb["position"]["y"] != mate["position"]["y"] + dv[1]
                            or nb["direction"] != mate["direction"]):
                        probs.append("exit-without-straight-discharge")
            else:
                pk = (b["position"]["x"] - 2 * dv[0], b["position"]["y"] - 2 * dv[1])
                mate = next((x for x in items
                             if x["position"]["x"] == pk[0] and x["position"]["y"] == pk[1]), None)
                if mate is None or mate.get("underground") != "entry" or mate["direction"] != b["direction"]:
                    probs.append("unpaired-exit")
            tk = (math.floor(b["position"]["x"]), math.floor(b["position"]["y"]))
            if tk in end_tiles:
                probs.append("shared-underground-end-tile")
            end_tiles.add(tk)
            if tk in _trunk_tiles or tk in blocked_tiles or tk in _connector_tiles:
                probs.append("underground-end-on-reserved-tile")
        return probs

    for _c in collectors:
        _probs = _validate_run_ug_pairs(_c.get("run") or [], _c["output"], _c.get("drill_direction"))
        if _probs:
            _c["connected"] = False
            warnings.append(f"run_invalid_ug drill at {_c['output']}: "
                            + ", ".join(sorted(set(_probs))))
    collector_belts = len({(b["position"]["x"], b["position"]["y"]) for c in collectors for b in c["run"]})  # shared corridor tiles counted once
    # --- Lane-aware throughput accounting. Every collector run carries
    # output_rate_per_drill; shared tiles accumulate. Collectors feed a
    # trunk from its near side (one lane) or far side (the other lane),
    # so a trunk's lane load at each tile is the cumulative rate of
    # entries at or before that tile, per side. Trunk ends feed the
    # connector; the connector is single-sided, so its load is the
    # cumulative trunk totals (plus any direct fallback entries).
    _tile_load: dict[tuple[int, int], float] = {}
    for c in collectors:
        for b in c["run"]:
            _t = (math.floor(b["position"]["x"]), math.floor(b["position"]["y"]))
            _tile_load[_t] = _tile_load.get(_t, 0.0) + output_rate_per_drill
    _max_tile_load = max(_tile_load.values(), default=0.0)
    _overloaded_collector_tiles = sorted(t for t, load in _tile_load.items() if lane_capacity and load > lane_capacity)
    _trunk_lane_loads: dict[str, dict[str, Any]] = {}
    _overloaded_trunk_tiles: list[tuple[int, int]] = []
    _max_trunk_lane_load = 0.0
    for _line in trunk_lines_detail:
        _cum = {"near": 0.0, "far": 0.0}
        _entries = [c for c in collectors if c.get("connected") and c.get("entry_trunk_fixed") == _line["fixed"]]
        def _along(c: dict[str, Any]) -> int:
            e = c["entry_tile"]
            return e[1] if _line["axis"] == "y" else e[0]
        for _k in range(_line["from"], _line["to"] + 1):
            for c in _entries:
                if _along(c) == _k:
                    _kind = c.get("entry_kind") or c.get("feed_side")
                    if _kind in _cum:
                        _cum[_kind] += output_rate_per_drill
                    elif _kind == "axial":
                        _cum["near"] += output_rate_per_drill  # conservative: lane unknown
                        _cum["far"] += output_rate_per_drill
            _peak = max(_cum.values())
            _max_trunk_lane_load = max(_max_trunk_lane_load, _peak)
            if lane_capacity and _peak > lane_capacity:
                _overloaded_trunk_tiles.append((_line["fixed"], _k) if _line["axis"] == "y" else (_k, _line["fixed"]))
        _trunk_lane_loads[str(_line["fixed"])] = {"near": _cum["near"], "far": _cum["far"],
                                                   "peak_lane_load": max(_cum.values()), "count": len(_entries),
                                                   "total": len(_entries) * output_rate_per_drill}
    # Connector: cumulative load along the connector path. A trunk end
    # enters the connector at the tile (fixed, conn_coord) / (conn_coord,
    # fixed); direct fallback entries enter at their entry_tile.
    _conn_path_tiles = [(math.floor(b["position"]["x"]), math.floor(b["position"]["y"])) for b in connector]
    _path_index = {t: idx for idx, t in enumerate(_conn_path_tiles)}
    _axis = 1 if long_x else 0
    def _conn_entry_index(tile: tuple[int, int]) -> int | None:
        if tile in _path_index:
            return _path_index[tile]
        for idx, t in enumerate(_conn_path_tiles):
            if t[_axis] >= tile[_axis]:
                return idx
        return len(_conn_path_tiles) - 1 if _conn_path_tiles else None
    _conn_inflow: dict[int, float] = {}  # long_x single-lane cumulative
    _conn_lane_inflow: dict[int, dict[str, float]] = {}  # long_y per-lane
    for _line in trunk_lines_detail:
        _total = _trunk_lane_loads[str(_line["fixed"])].get("total", 0.0)
        if not _total:
            continue
        if long_x:
            _idx = _conn_entry_index((max(xs) + 1, _line["fixed"]))
            if _idx is not None:
                _conn_inflow[_idx] = _conn_inflow.get(_idx, 0.0) + _total
        else:
            # West trunk (min fixed) enters from the south at the
            # connector start; east trunk (max fixed) from the north
            # at the goal tile.
            if _line["fixed"] == min(trunk_fixed):
                _idx = _conn_entry_index((_conn_start_x, max(ys) + 1))
                _lane = "south"
            else:
                _idx = _conn_entry_index((max(trunk_fixed), max(ys) + 1))
                _lane = "north"
            if _idx is not None:
                _conn_lane_inflow.setdefault(_idx, {})[_lane] = _conn_lane_inflow.setdefault(_idx, {}).get(_lane, 0.0) + _total
    for c in collectors:
        if c.get("connected") and c.get("entry_trunk_fixed") is None and c.get("entry_tile") is not None:
            _idx = _conn_entry_index(c["entry_tile"])
            if _idx is None:
                continue
            if long_x:
                _conn_inflow[_idx] = _conn_inflow.get(_idx, 0.0) + output_rate_per_drill
            else:
                _lane = "north" if c.get("entry_kind") == "connector_near" else "south"
                _conn_lane_inflow.setdefault(_idx, {})[_lane] = _conn_lane_inflow.setdefault(_idx, {}).get(_lane, 0.0) + output_rate_per_drill
    _overloaded_connector_tiles = []
    if long_x:
        _max_connector_load = 0.0
        _cum_conn = 0.0
        for _idx, t in enumerate(_conn_path_tiles):
            _cum_conn += _conn_inflow.get(_idx, 0.0)
            _max_connector_load = max(_max_connector_load, _cum_conn)
            if lane_capacity and _cum_conn > lane_capacity:
                _overloaded_connector_tiles.append(t)
        connector_lane_loads = {"single": _max_connector_load}
    else:
        _cum_lane = {"north": 0.0, "south": 0.0}
        _max_connector_load = 0.0
        for _idx, t in enumerate(_conn_path_tiles):
            for _lane, _load in _conn_lane_inflow.get(_idx, {}).items():
                _cum_lane[_lane] += _load
            _max_connector_load = max(_max_connector_load, max(_cum_lane.values()))
            if lane_capacity and max(_cum_lane.values()) > lane_capacity:
                _overloaded_connector_tiles.append(t)
        connector_lane_loads = dict(_cum_lane)
    _capacity_ok = not _overloaded_collector_tiles and not _overloaded_trunk_tiles and not _overloaded_connector_tiles
    _lane_peaks = [_max_tile_load, _max_trunk_lane_load, _max_connector_load]
    _max_lane_utilization = (max(_lane_peaks) / lane_capacity) if lane_capacity and _lane_peaks else None
    throughput_plan = {
        "output_rate_per_drill": output_rate_per_drill,
        "total_output_rate": total_rate,
        "belt_throughput": belt_throughput,
        "lanes": lanes,
        "lane_capacity": lane_capacity,
        "single_side_capacity": lane_capacity,
        "dual_side_capacity": belt_throughput,
        "feed_split": {"near": sum(1 for c in collectors if c.get("feed_side") == "near"),
                       "far": sum(1 for c in collectors if c.get("feed_side") == "far")},
        "max_collector_tile_load": _max_tile_load,
        "max_connector_lane_load": _max_connector_load,
        "max_trunk_lane_load": _max_trunk_lane_load,
        "trunk_lane_loads": _trunk_lane_loads,
        "connector_lane_loads": connector_lane_loads,
        "max_lane_utilization": _max_lane_utilization,
        "entry_kinds": {k: sum(1 for c in collectors if c.get("entry_kind") == k)
                        for k in sorted({c.get("entry_kind") for c in collectors if c.get("entry_kind")})},
        "overloaded_collector_tiles": _overloaded_collector_tiles,
        "overloaded_trunk_tiles": _overloaded_trunk_tiles,
        "overloaded_connector_tiles": _overloaded_connector_tiles,
        "capacity_ok": _capacity_ok,
    }
    if not _capacity_ok:
        warnings.append(
            f"transport capacity: lane load exceeds single-lane capacity "
            f"({lane_capacity:g}/s): connector overloaded at {_overloaded_connector_tiles[:4]}, "
            f"trunk overloaded at {_overloaded_trunk_tiles[:4]}, "
            f"collector tiles overloaded at {_overloaded_collector_tiles[:4]}; split feeds or widen the connector")
    elif _max_lane_utilization is not None and _max_lane_utilization > 0.8:
        warnings.append(f"lane utilization above 80% headroom threshold (max_lane_utilization={_max_lane_utilization:.3f}); consider widening the connector or adding a trunk pair")
    # --- Merge splitters: PAUSED (P0, 2026-12-26). Automatic splitter
    # generation grouped logical runs by entry_tile and assumed >= 2
    # physical inputs per splitter; in practice many runs shared one
    # physical corridor, so the splitter had a single input and the
    # per-lane halving assumption was fictional. Entry distribution
    # (entry-port routing, P1) is the fix; splitter generation stays
    # off until entry ports are physically distinct per input.
    merge_splitters: list[dict[str, Any]] = []
    throughput_plan["merge_splitter_count"] = 0
    throughput_plan["merge_splitters"] = merge_splitters
    transport_plan = {
        "collectors": collectors,
        "collector_count": len(collectors),
        "collector_belts": collector_belts,
        "trunks": {"count": len(trunk_lines_detail), "pairs": trunk_pairs, "belts_each": span,
                   "long_axis": "x" if long_x else "y", "dual_side_feed": True, "lines": trunk_lines_detail},
        "total_output_rate": total_rate,
        "throughput": throughput_plan,
        "connector": connector,
        "connector_return": connector_return,
        "merge_splitters": merge_splitters,
        "sink": {"connector": connector, "belt_end_direction": connector_direction,
                 "inserter": sink_inserter, "chest": sink_chest,
                 "position": sink_inserter["position"], "chest_position": sink_chest["position"],
                 "inserter_direction": sink_inserter["direction"],
                 "note": "steel-chest is a passive buffer, NOT a logistics-network chest; ore leaves via rail loading station (plan_station/plan_haul), not bots. Connect sink to station via plan_station"},
    }
    # Belt materials = unique tiles across trunk lines (footprint tiles
    # excluded, as in joint_to_items), collector runs and the connector.
    # Runs and connector tiles can overlap trunk tiles, so a plain sum
    # over-counts; count the union, matching joint_to_items exactly.
    _belt_union: set[tuple[int, int]] = set()
    for line in trunk_lines_detail:
        for k in range(line["from"], line["to"] + 1):
            tile = (k, line["fixed"]) if line["axis"] == "x" else (line["fixed"], k)
            if tile not in footprint_tiles:
                _belt_union.add(tile)
    for c in collectors:
        for b in c["run"]:
            _belt_union.add((math.floor(b["position"]["x"]), math.floor(b["position"]["y"])))
    for b in connector:
        _belt_union.add((math.floor(b["position"]["x"]), math.floor(b["position"]["y"])))
    for b in connector_return:
        _belt_union.add((math.floor(b["position"]["x"]), math.floor(b["position"]["y"])))
    for _sp in merge_splitters:
        for _ft in _sp["footprint_tiles"]:
            _belt_union.discard(_ft)
    # --- Hop post-pass: a collector belt row whose centre is only 2.0
    # tiles from a hop centre overlaps the roboport collision box
    # (+-1.7) by 0.2 tile and destroys the hop ghost when it builds
    # (live 2026-12-25: hop (526.5,-68.5) eaten by belt row y=-66.5;
    # the pre-pass only knew trunk/connector geometry). Relocate any
    # hop that has a belt tile within 2.5 tiles to the nearest tile
    # that is >= 2.5 from every belt tile, outside drill footprints /
    # output / pole tiles, and still inside construction radius of
    # both the main roboport entry and the drill centroid.
    if logistics_plan.get("positions") and infra:
        _entry_pos = ((infra.get("roboports") or {}).get("nearest_powered") or {}).get("entry", {}).get("position")
        _pole_tiles = {(math.floor(pp["x"]), math.floor(pp["y"])) for pp in list(power_plan.get("local_poles") or []) + list(power_plan.get("chain_poles") or [])}
        _belt_centres = [(tx + 0.5, ty + 0.5) for tx, ty in _belt_union]
        for _sp in merge_splitters:
            _belt_centres.append((_sp["position"]["x"], _sp["position"]["y"]))
        def _hop_ok(tx: int, ty: int, cx: float, cy: float, prev_pos=None, next_pos=None, is_last: bool = False) -> bool:
            if (tx, ty) in output_tiles:
                return False
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    if (tx + dx, ty + dy) in footprint_tiles:
                        return False
            for dx in range(-2, 3):
                for dy in range(-2, 3):
                    if (tx + dx, ty + dy) in _pole_tiles:
                        return False
            if any(math.hypot(cx - bx, cy - by) < 2.5 for bx, by in _belt_centres):
                return False
            # Chain continuity: within radius-1 of the entry or of the
            # previous hop; only the last hop must reach the centroid.
            _near_prev = (_entry_pos and math.hypot(cx - _entry_pos["x"], cy - _entry_pos["y"]) <= float(construction_radius) - 1.0) or (prev_pos and math.hypot(cx - prev_pos["x"], cy - prev_pos["y"]) <= float(construction_radius) - 1.0)
            if not _near_prev:
                return False
            if next_pos and math.hypot(cx - next_pos["x"], cy - next_pos["y"]) > float(construction_radius) - 1.0:
                return False
            if is_last and math.hypot(cx - centroid["x"], cy - centroid["y"]) > float(construction_radius):
                return False
            return True
        _new_positions = []
        for _hi, _hop in enumerate(logistics_plan["positions"]):
            _hx, _hy = math.floor(_hop["x"]), math.floor(_hop["y"])
            _prev = _new_positions[-1] if _new_positions else None
            _next = logistics_plan["positions"][_hi + 1] if _hi + 1 < len(logistics_plan["positions"]) else None
            if _hop_ok(_hx, _hy, _hop["x"], _hop["y"], prev_pos=_prev, next_pos=_next, is_last=_hi == len(logistics_plan["positions"]) - 1):
                _new_positions.append(_hop)
                continue
            _moved = None
            for _ring in range(1, 9):
                for _dx in range(-_ring, _ring + 1):
                    for _dy in range(-_ring, _ring + 1):
                        if max(abs(_dx), abs(_dy)) != _ring:
                            continue
                        _cand = (_hx + _dx, _hy + _dy)
                        if _hop_ok(_cand[0], _cand[1], _cand[0] + 0.5, _cand[1] + 0.5, prev_pos=_prev, next_pos=_next, is_last=_hi == len(logistics_plan["positions"]) - 1):
                            _moved = _pos(_cand[0] + 0.5, _cand[1] + 0.5)
                            break
                    if _moved:
                        break
                if _moved:
                    break
            if _moved:
                warnings.append(f"frog-hop relocated from {_hop} to {_moved} (belt within 2.5 tiles or pole/footprint within 1 tile)")
                _new_positions.append(_moved)
            else:
                warnings.append(f"frog-hop at {_hop} is in an unsafe zone (belt/pole/footprint) and no safe relocation found (may be eaten)")
                _new_positions.append(_hop)
        logistics_plan["positions"] = _new_positions
    # --- Dedicated power poles for frog-hops and the sink inserter.
    # Live 2026-12-25: a hop 6 tiles from the nearest chain pole stayed
    # unpowered (no electric_network_id) and stalled the whole far half;
    # the sink inserter likewise had no pole in range. Guarantee a pole
    # within connection distance of each hop (ring 2 = just outside the
    # 4x4 roboport box) and of the sink inserter (ring 1+), on a tile
    # free of footprints/outputs/belts/poles/hop boxes.
    _hop_tiles = [_tile(p) for p in (logistics_plan.get("positions") or [])]
    _pole_tiles_all = {(math.floor(pp["x"]), math.floor(pp["y"])) for pp in list(power_plan.get("local_poles") or []) + list(power_plan.get("chain_poles") or [])}
    _sink_tiles = {_tile(sink_inserter["position"]), _tile(sink_chest["position"])}
    def _free_power_tile(tx: int, ty: int) -> bool:
        if (tx, ty) in footprint_tiles or (tx, ty) in output_tiles or (tx, ty) in _belt_union:
            return False
        if (tx, ty) in _pole_tiles_all or (tx, ty) in _sink_tiles:
            return False
        # A hop's 4x4 box spans tiles hx-1..hx+2 x hy-1..hy+2 (centre
        # .5); a pole inside it destroys the roboport ghost. Ring-2
        # tiles west/north of the hop are outside the box and safe.
        return all(not (hx - 1 <= tx <= hx + 2 and hy - 1 <= ty <= hy + 2) for hx, hy in _hop_tiles)
    def _ring_pole(centre_tile: tuple[int, int], rings: tuple[int, ...]):
        for d in rings:
            for dx in range(-d, d + 1):
                for dy in range(-d, d + 1):
                    if max(abs(dx), abs(dy)) != d:
                        continue
                    if _free_power_tile(centre_tile[0] + dx, centre_tile[1] + dy):
                        return _pos(centre_tile[0] + dx + 0.5, centre_tile[1] + dy + 0.5)
        return None
    _hop_poles: list[dict[str, float]] = []
    for _ht in _hop_tiles:
        _p = _ring_pole(_ht, (2, 3))
        if _p:
            _hop_poles.append(_p)
            _pole_tiles_all.add(_tile(_p))
        else:
            warnings.append(f"frog-hop at {_ht} has no free tile for a dedicated power pole within 3 tiles")
    _sink_pole = _ring_pole(_tile(sink_inserter["position"]), (1, 2, 3))
    if not _sink_pole:
        warnings.append("sink inserter has no free tile for a dedicated power pole within 3 tiles")
    if _hop_poles or _sink_pole:
        power_plan.setdefault("local_poles", []).extend(_hop_poles + ([_sink_pole] if _sink_pole else []))
        power_plan["local_pole_count"] = len(power_plan["local_poles"])
        if _hop_poles:
            power_plan["hop_poles"] = _hop_poles
        if _sink_pole:
            power_plan["sink_pole"] = _sink_pole
        materials["medium-electric-pole"] = materials.get("medium-electric-pole", 0) + len(_hop_poles) + (1 if _sink_pole else 0)
    _under_tiles = {(math.floor(b["position"]["x"]), math.floor(b["position"]["y"]))
                    for c in collectors for b in c["run"] if b.get("underground")}
    materials[belt_name] = len(_belt_union - _under_tiles)
    if _under_tiles:
        # One underground belt spans an entry+exit pair (2 tiles), and
        # joint_to_items emits one item per end -- count belts, not tiles.
        materials["express-underground-belt"] = sum(
            1 for c in collectors for b in c["run"] if b.get("underground") == "entry")
    materials["steel-chest"] = materials.get("steel-chest", 0) + 1
    materials["bulk-inserter"] = materials.get("bulk-inserter", 0) + 1
    shortfalls: dict[str, int] = {}
    if inventory:
        for item, need in materials.items():
            if inventory.get(item, 0) < need:
                shortfalls[item] = need - inventory.get(item, 0)
        if shortfalls:
            warnings.append(f"material shortfall {shortfalls}: report it, do not force-build")
    checks += [
        "verify each local pole is within ~3 tiles of the drills it supplies",
        "verify each frog-hop roboport is powered before building the next hop",
        "verify every collector run reaches a trunk line (connected=true) and flows toward the trunk",
        "verify trunk ends connect to the sink chest/inserter",
        "verify each collector entry_kind matches the actual last step into its trunk (near/far perpendicular, axial = trunk_flow), and that no (entry_tile, entry_kind) is used twice",
        "verify (long_y) the connector_return U feeds the connector from the south lane and the east trunk from the north lane; max_lane_utilization <= 1.0",
    ]
    assumed = [a for a in assumptions if a["source"] == "assumed_default"]
    if assumed:
        warnings.append(f"{len(assumed)} numeric inputs use assumed defaults: " + ", ".join(f"{a['key']}={a['value']}" for a in assumed))
    return {
        "dry_run": True,
        "drill_name": drill_name,
        "belt_name": belt_name,
        "drill_count": len(drills),
        "power_plan": power_plan,
        "logistics_plan": logistics_plan,
        "transport_plan": transport_plan,
        "materials": materials,
        "shortfalls": shortfalls,
        "warnings": warnings,
        "checks": checks,
        "assumptions": assumptions,
        "fact_summary": {
            "assumed": len(assumed),
            "from_facts": sum(1 for a in assumptions if a["source"] == "fact"),
            "from_caller": sum(1 for a in assumptions if a["source"] == "caller_param"),
        },
        "execute_with": "build_plan_ghosts (preview first, then apply)",
    }


def joint_to_items(candidate: dict[str, Any], joint_plan: dict[str, Any]) -> list[dict[str, Any]]:
    """Translate a candidate + joint plan into build_plan_ghosts items.

    Single canonical mapping: drills, seam trunk belts, collector belts
    (output tile, trunk flow), end connector, sink inserter/chest, local
    and chain poles, substation, frog-hop roboports. Trunk tiles on drill
    footprints are skipped (unbuildable)."""
    drill_name = joint_plan.get("drill_name", "electric-mining-drill")
    belt_name = joint_plan.get("belt_name", "express-transport-belt")
    transport = joint_plan["transport_plan"]
    items: list[dict[str, Any]] = []
    for d in candidate.get("drills") or []:
        items.append({"name": drill_name, "position": d["position"], "direction": d.get("direction", 0)})
    footprints: set[tuple[int, int]] = set()
    for d in candidate.get("drills") or []:
        cx, cy = _tile(d["position"])
        footprints |= _footprint_tiles((cx, cy), 3)
    _belt_tiles: dict[tuple[float, float], int] = {}
    def _add_belt(pos, direction):
        # Round-2 advisor P1: a tile clash is no longer silent. Same
        # direction = benign duplicate (skip); DIFFERENT direction on the
        # same tile = a real disagreement between routes -- keep the first
        # (Factorio cannot hold two belts on one tile) but record it as a
        # warning so the plan is not falsely certified.
        key = (pos["x"], pos["y"])
        if key in _belt_tiles:
            if _belt_tiles[key] != direction:
                _warns.append(f"belt tile {key} direction conflict: kept {_belt_tiles[key]}, wanted {direction}")
            return
        _belt_tiles[key] = direction
        items.append({"name": belt_name, "position": pos, "direction": direction})
    _splitter_tiles: set[tuple[int, int]] = set()
    for _sp in transport.get("merge_splitters") or []:
        _splitter_tiles |= {tuple(t) for t in _sp.get("footprint_tiles", [])}
    # Underground belts FIRST, as explicit pairs (codex P0-5: pure
    # serializer -- no orphan self-heal, no silent tile suppression).
    # A pair = (entry input item, exit output item) read from the run
    # records; both ends are emitted or neither is. A pair whose tile is
    # already taken (by an earlier pair or a belt) is skipped with a
    # warning instead of being fabricated or dropped silently.
    _DIR_VEC = {0: (0, -1), 4: (1, 0), 8: (0, 1), 12: (-1, 0)}
    _warns = joint_plan.setdefault("warnings", [])
    _seen_pairs: set[tuple[float, float, int]] = set()
    for c in transport["collectors"]:
        _run = c.get("run") or []
        for _idx, belt in enumerate(_run):
            if belt.get("underground") != "entry":
                continue
            _dv = _DIR_VEC.get(belt["direction"])
            if _dv is None:
                _warns.append(f"ug pair at {belt['position']} has bad direction")
                continue
            _ep = (belt["position"]["x"], belt["position"]["y"])
            _xp = (_ep[0] + 2 * _dv[0], _ep[1] + 2 * _dv[1])
            _mate = next((b for b in _run[_idx + 1:]
                          if b["position"]["x"] == _xp[0] and b["position"]["y"] == _xp[1]
                          and b.get("underground") == "exit" and b["direction"] == belt["direction"]), None)
            if _mate is None:
                _warns.append(f"ug pair at {_ep} missing exit complement (run segment stays disconnected)")
                continue
            _pkey = (_ep[0], _ep[1], belt["direction"])
            if _pkey in _seen_pairs:
                continue
            if _ep in _belt_tiles or _xp in _belt_tiles:
                _warns.append(f"ug pair at {_ep} skipped: tile already taken by another placement")
                continue
            _seen_pairs.add(_pkey)
            _belt_tiles[_ep] = belt["direction"]
            _belt_tiles[_xp] = belt["direction"]
            items.append({"name": "express-underground-belt", "position": belt["position"],
                          "direction": belt["direction"], "type": "input"})
            items.append({"name": "express-underground-belt", "position": _mate["position"],
                          "direction": belt["direction"], "type": "output"})
    for line in transport["trunks"]["lines"]:
        for k in range(line["from"], line["to"] + 1):
            tile = (k, line["fixed"]) if line["axis"] == "x" else (line["fixed"], k)
            if tile in footprints or tile in _splitter_tiles:
                continue  # splitter occupies this tile (2-wide footprint)
            _add_belt(_pos(tile[0] + 0.5, tile[1] + 0.5), line["direction"])
    for c in transport["collectors"]:
        for belt in c.get("run") or []:
            if not belt.get("underground"):
                _add_belt(belt["position"], belt["direction"])
        if not c.get("run"):
            _add_belt(c["output"], c.get("direction", 0))
    for belt in transport.get("connector") or []:
        if (math.floor(belt["position"]["x"]), math.floor(belt["position"]["y"])) in _splitter_tiles:
            continue  # splitter occupies this tile (2-wide footprint)
        _add_belt(belt["position"], belt["direction"])
    for belt in transport.get("connector_return") or []:
        _add_belt(belt["position"], belt["direction"])
    for _sp in transport.get("merge_splitters") or []:
        items.append({"name": _sp["name"], "position": _sp["position"], "direction": _sp["direction"]})
    sink = transport["sink"]
    items.append({"name": sink["inserter"]["name"], "position": sink["inserter"]["position"],
                  "direction": sink["inserter"]["direction"]})
    items.append({"name": sink["chest"]["name"], "position": sink["chest"]["position"],
                  "direction": sink["chest"]["direction"]})
    power = joint_plan.get("power_plan") or {}
    for p in list(power.get("local_poles") or []) + list(power.get("chain_poles") or []):
        items.append({"name": "medium-electric-pole", "position": p, "direction": 0})
    if power.get("substation_position"):
        items.append({"name": "substation", "position": power["substation_position"], "direction": 0})
    for p in (joint_plan.get("logistics_plan") or {}).get("positions") or []:
        items.append({"name": "roboport", "position": p, "direction": 0})
    return items
