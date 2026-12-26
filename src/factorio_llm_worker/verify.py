"""P7 post-build verification: Expected (candidate + joint plan) vs Actual (inspect_build).

Pure functions only. Every check is a CheckResult dict:
  {rule_id, phase: "Post-build", status: PASS|FAIL|UNKNOWN, expected, actual,
   evidence, cause?}
UNKNOWN never folds into PASS. FAIL/UNKNOWN carry a root-cause category:
  fact | model | perception | generator | validator | snapshot | executor | runtime
Anomalies are recorded as hypotheses to re-verify, never promoted to rules here.
"""

from __future__ import annotations

import math
from typing import Any

# 2.1 drill status values (pitfall AB-2): 1/38 working, 60 no_power.
_WORKING_STATUSES = {1, 38}
_NO_POWER_STATUS = 60


def _tile(pos: dict[str, Any]) -> tuple[int, int]:
    return (math.floor(pos["x"]), math.floor(pos["y"]))


def _check(rule_id: str, status: str, expected: Any, actual: Any, evidence: str, cause: str | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {
        "rule_id": rule_id, "phase": "Post-build", "status": status,
        "expected": expected, "actual": actual, "evidence": evidence,
    }
    if cause:
        out["cause"] = cause
    return out


def _index(observed: dict[str, Any], key: str) -> dict[tuple[int, int], dict[str, Any]]:
    out: dict[tuple[int, int], dict[str, Any]] = {}
    for entry in observed.get(key) or []:
        pos = entry.get("position")
        if isinstance(pos, dict):
            out[_tile(pos)] = entry
    return out


def _drill_status(entry: dict[str, Any]) -> str:
    """Return 'working' | 'no_power' | 'unknown' from a raw drill entry."""
    status = entry.get("status")
    if status is None:
        return "unknown"
    if status in _WORKING_STATUSES:
        return "working"
    if status == _NO_POWER_STATUS:
        return "no_power"
    return "unknown"


def verify_build(*, candidate: dict[str, Any], joint_plan: dict[str, Any] | None, observed: dict[str, Any]) -> dict[str, Any]:
    """Compare a mine candidate + joint plan against an inspect_build payload."""
    checks: list[dict[str, Any]] = []
    drills_expected = candidate.get("drills") or []
    if not drills_expected:
        raise ValueError("candidate has no drills to verify")
    outputs = candidate.get("output_tiles") or []
    drills_obs = _index(observed, "drills")
    belts_obs = _index(observed, "belts")
    poles_obs = _index(observed, "poles")
    ports_obs = _index(observed, "roboports")
    ghosts = observed.get("ghosts") or []
    ghost_tiles = {_tile(g["position"]): g for g in ghosts if isinstance(g.get("position"), dict)}
    truncated = bool((observed.get("meta") or {}).get("truncated"))
    if truncated:
        checks.append(_check("inspect.truncated", "UNKNOWN", "complete scan", "truncated",
                             "inspect_build meta.truncated=true; census may be incomplete", cause="perception"))

    # --- Drills: presence, direction, power, working status.
    missing, unpowered, wrong_dir, bad_status = [], [], [], []
    for drill in drills_expected:
        tile = _tile(drill["position"])
        entry = drills_obs.get(tile)
        if entry is None:
            missing.append(tile)
            continue
        if "direction" in drill and isinstance(entry.get("direction"), int) and entry["direction"] != drill["direction"]:
            wrong_dir.append(tile)
        if entry.get("electric_network_id") is None:
            unpowered.append(tile)
        state = _drill_status(entry)
        if state == "no_power":
            bad_status.append((tile, "no_power"))
        elif state == "unknown":
            bad_status.append((tile, "unknown"))
    present = len(drills_expected) - len(missing)
    checks.append(_check("drills.presence", "PASS" if not missing else "FAIL",
                         len(drills_expected), present,
                         "drill tiles present in inspect_build",
                         cause=None if not missing else ("executor" if any(t in ghost_tiles for t in missing) else "generator")))
    if wrong_dir:
        checks.append(_check("drills.direction", "FAIL", "planned directions", wrong_dir, "observed direction differs", cause="generator"))
    if unpowered:
        checks.append(_check("drills.powered", "FAIL", "all drills on an electric network", unpowered,
                             "electric_network_id missing", cause="runtime"))
    elif present:
        checks.append(_check("drills.powered", "PASS", "all drills on an electric network", len(unpowered), "electric_network_id present"))
    for tile, state in bad_status:
        if state == "no_power":
            checks.append(_check("drills.working", "FAIL", "working", f"status=60 (no_power) at {tile}",
                                 "2.1 status 60 = no_power", cause="runtime"))
        else:
            checks.append(_check("drills.working", "UNKNOWN", "working", f"status unknown at {tile}",
                                 "status field missing/unrecognised; do not assume PASS", cause="perception"))
    if present and not bad_status and not unpowered:
        checks.append(_check("drills.working", "PASS", "working", present, "all present drills report working status"))

    # --- Collectors: one belt on each drill output tile, plus every belt
    # along each collector run, facing the run's planned direction. Runs
    # travel through alleys in varying directions (not a single trunk flow),
    # so direction is checked per run tile, not against the trunk flow.
    missing_collectors = [ _tile(o) for o in outputs if _tile(o) not in belts_obs ]
    checks.append(_check("transport.collectors", "PASS" if not missing_collectors else "FAIL",
                         len(outputs), len(outputs) - len(missing_collectors),
                         "belts on drill output tiles", cause=None if not missing_collectors else "executor"))
    if joint_plan:
        bad_run_tiles, run_tiles = [], 0
        for coll in (joint_plan.get("transport_plan") or {}).get("collectors") or []:
            for belt in coll.get("run") or []:
                run_tiles += 1
                entry = belts_obs.get(_tile(belt["position"]))
                if entry is None or entry.get("direction") != belt.get("direction"):
                    bad_run_tiles.append(_tile(belt["position"]))
        checks.append(_check("transport.collector_runs", "PASS" if not bad_run_tiles else "FAIL",
                             run_tiles, run_tiles - len(bad_run_tiles),
                             "belts present along collector runs with planned directions",
                             cause=None if not bad_run_tiles else "executor"))
        # Directed chain walk (codex P1: presence+direction is not enough;
        # trace each run step-to-step and the trunk/connector chain so a
        # broken mine can no longer verify FUNCTIONAL).
        # Round-2 advisor P0: the LIVE inspect_build payload carries
        # belts/ghosts/other BUCKETS and never an 'entities' list, so the
        # old entities-only path silently skipped mate checks and could
        # certify a broken chain. Consume the real buckets instead.
        _DIR_VEC_V = {0: (0, -1), 4: (1, 0), 8: (0, 1), 12: (-1, 0)}
        entities_obs = _index(observed, "entities") if observed.get("entities") else None

        def _present(t):
            # Real payload: built = tile in a built bucket (belts), pending =
            # ghost tile. Legacy fixtures with an 'entities' list keep their
            # original semantics.
            if entities_obs is not None:
                ent = entities_obs.get(t)
                if ent is None:
                    return "missing"
                if ent.get("name") == "entity-ghost":
                    return "pending"
                return "built"
            if t in belts_obs:
                return "built"
            if t in ghost_tiles:
                return "pending"
            return "missing"

        chain_problems = []
        for coll in (joint_plan.get("transport_plan") or {}).get("collectors") or []:
            run = coll.get("run") or []
            for a, b in zip(run, run[1:]):
                dv = _DIR_VEC_V.get(a.get("direction"))
                ta, tb = _tile(a["position"]), _tile(b["position"])
                if a.get("underground") == "entry":
                    if (dv is None or tb != (ta[0] + 2 * dv[0], ta[1] + 2 * dv[1])
                            or b.get("underground") != "exit"
                            or b.get("direction") != a.get("direction")):
                        chain_problems.append(f"broken pair at {ta}")
                elif dv is None or tb != (ta[0] + dv[0], ta[1] + dv[1]):
                    chain_problems.append(f"run break at {ta}")
            for it in run:
                if _present(_tile(it["position"])) == "missing":
                    chain_problems.append(f"missing run tile {_tile(it['position'])}")
        checks.append(_check("transport.run_chain", "PASS" if not chain_problems else "FAIL",
                             "every run step adjacent and present",
                             len(chain_problems), "; ".join(chain_problems[:6]),
                             cause="planner" if chain_problems else None))
        tp_v = joint_plan.get("transport_plan") or {}
        trunk_problems = []
        for line in (tp_v.get("trunks") or {}).get("lines") or []:
            for k in range(line["from"], line["to"] + 1):
                t = (k, line["fixed"]) if line["axis"] == "x" else (line["fixed"], k)
                if _present(t) == "missing":
                    trunk_problems.append(f"trunk gap at {t}")
        conn = tp_v.get("connector") or []
        for a, b in zip(conn, conn[1:]):
            dv = _DIR_VEC_V.get(a.get("direction"))
            ta, tb = _tile(a["position"]), _tile(b["position"])
            if dv is None or tb != (ta[0] + dv[0], ta[1] + dv[1]):
                trunk_problems.append(f"connector break at {ta}")
        checks.append(_check("transport.trunk_connector_chain", "PASS" if not trunk_problems else "FAIL",
                             "trunk+connector contiguous and present",
                             len(trunk_problems), "; ".join(trunk_problems[:6]),
                             cause="planner" if trunk_problems else None))
        # UGB mate identity: every planned pair's observed end must report
        # the planned mate (built or ghost), never a wrong partner. Round-2
        # advisor P0: this ran ONLY on legacy 'entities' payloads and was
        # silently skipped for the live bucket shape; two input ends with no
        # mate verified FUNCTIONAL. Now always runs against belts_obs.
        mate_problems = []
        for coll in (joint_plan.get("transport_plan") or {}).get("collectors") or []:
            for b in coll.get("run") or []:
                if b.get("underground") != "entry":
                    continue
                dv = _DIR_VEC_V.get(b.get("direction"))
                ta = _tile(b["position"])
                exp_mate = (ta[0] + 2 * dv[0], ta[1] + 2 * dv[1]) if dv else None
                if _present(ta) == "pending":
                    continue  # ghost not yet materialised; mate check N/A
                ent = (entities_obs or belts_obs).get(ta)
                if ent is None:
                    mate_problems.append(f"pair missing at {ta}")
                    continue
                if entities_obs is not None and ent.get("name") == "entity-ghost":
                    continue  # pending, mate not yet materialised
                mate = ent.get("ug_mate")
                if mate is None or _tile(mate) != exp_mate:
                    mate_problems.append(f"wrong mate at {ta}: {mate} != {exp_mate}")
        checks.append(_check("transport.ug_mate", "PASS" if not mate_problems else "FAIL",
                             "every underground end reports its planned mate",
                             len(mate_problems), "; ".join(mate_problems[:6]),
                             cause="runtime" if mate_problems else None))
        # Sink end (round-2 advisor P0): the final collector edge must reach
        # the sink inserter + chest. The old code never verified this.
        other_obs = _index(observed, "other")
        sink_v = tp_v.get("sink") or {}
        sink_problems = []
        for kind, key in (("inserter", "inserter"), ("chest", "chest")):
            it = sink_v.get(key) or {}
            pos = it.get("position")
            if not isinstance(pos, dict):
                continue
            t = _tile(pos)
            ent = other_obs.get(t) or belts_obs.get(t)
            if ent is None:
                sink_problems.append(f"sink {kind} missing at {t}")
            elif ent.get("name") == "entity-ghost":
                sink_problems.append(f"sink {kind} pending at {t}")
        cret = tp_v.get("connector_return") or []
        for belt in cret:
            pos = belt.get("position")
            if isinstance(pos, dict) and _tile(pos) not in belts_obs and _tile(pos) not in ghost_tiles:
                sink_problems.append(f"connector_return tile missing at {_tile(pos)}")
        checks.append(_check("transport.sink_end", "PASS" if not sink_problems else "FAIL",
                             "sink inserter + chest + connector_return present",
                             len(sink_problems), "; ".join(sink_problems[:6]),
                             cause="executor" if sink_problems else None))
        unconnected = [c.get("output") for c in (joint_plan.get("transport_plan") or {}).get("collectors") or [] if not c.get("connected")]
        if unconnected:
            checks.append(_check("transport.collector_connectivity", "FAIL", "all collectors connected",
                                 unconnected, "planned collector has no route to the sink end",
                                 cause="generator"))

    # --- Joint plan: poles, substation, roboport hops, trunk lines.
    if joint_plan:
        power = joint_plan.get("power_plan") or {}
        expected_poles = list(power.get("local_poles") or []) + list(power.get("chain_poles") or [])
        if power.get("substation_position"):
            expected_poles.append(power["substation_position"])
        # Only poles inside the inspect scan area can be observed; chain
        # poles south of the scan area are not missing, just unscanned
        # (live false FAIL 2026-12-25: 4 chain poles outside area).
        _area = (observed.get("meta") or {}).get("area") or {}
        _lt, _rb = _area.get("left_top"), _area.get("right_bottom")
        if _lt and _rb:
            expected_poles = [p for p in expected_poles
                              if _lt["x"] <= _tile(p)[0] < _rb["x"] and _lt["y"] <= _tile(p)[1] < _rb["y"]]
        # Chain positions are fractional; a built pole within 1 tile counts.
        def _pole_near(pos):
            tx, ty = _tile(pos)
            return any(abs(bx - tx) <= 1 and abs(by - ty) <= 1 for bx, by in poles_obs)
        missing_poles = [_tile(p) for p in expected_poles if not _pole_near(p)]
        checks.append(_check("power.poles", "PASS" if not missing_poles else "FAIL",
                             len(expected_poles), len(expected_poles) - len(missing_poles),
                             "poles/substation at planned tiles", cause=None if not missing_poles else "executor"))
        logistics = joint_plan.get("logistics_plan") or {}
        if logistics.get("kind") == "frog_hop":
            # Planned hop positions are fractional; the built roboport
            # snaps to a tile centre, so compare within +-1 tile.
            hops = [_tile(p) for p in logistics.get("positions") or []]
            missing_hops = [t for t in hops if not any(abs(bx - t[0]) <= 1 and abs(by - t[1]) <= 1 for bx, by in ports_obs)]
            checks.append(_check("logistics.roboports", "PASS" if not missing_hops else "FAIL",
                                 len(hops), len(hops) - len(missing_hops),
                                 "frog-hop roboports at planned tiles", cause=None if not missing_hops else "executor"))
        transport = joint_plan.get("transport_plan") or {}
        # Belts cannot be built on drill footprints: exempt those tiles.
        footprints = set()
        for dr in drills_expected:
            cx, cy = _tile(dr["position"])
            footprints |= {(cx + dx, cy + dy) for dx in (-1, 0, 1) for dy in (-1, 0, 1)}
        # Splitter footprint tiles hold a splitter, not a belt.
        splitter_tiles = set()
        for _sp in (transport.get("merge_splitters") or []):
            for _ft in _sp.get("footprint_tiles") or []:
                splitter_tiles.add(tuple(_ft))
        for line in (transport.get("trunks") or {}).get("lines") or []:
            if line.get("axis") == "x":
                tiles = [(k, line["fixed"]) for k in range(line["from"], line["to"] + 1)]
            else:
                tiles = [(line["fixed"], k) for k in range(line["from"], line["to"] + 1)]
            buildable = [t for t in tiles if t not in footprints and t not in poles_obs and t not in splitter_tiles]  # pole-occupied and splitter tiles are unbuildable too
            have = sum(1 for t in buildable if t in belts_obs)
            checks.append(_check(f"transport.trunk.{line['axis']}:{line['fixed']}",
                                 "PASS" if have >= len(buildable) else "FAIL",
                                 len(buildable), have, "belts along planned trunk line (footprint/splitter tiles exempt)",
                                 cause=None if have >= len(buildable) else "executor"))

    # --- Residual ghosts: planned but not yet built.
    if ghosts:
        checks.append(_check("build.ghosts_residual", "FAIL", 0, len(ghosts),
                             "entity-ghost entries remain; lifecycle is GHOST_PLACED, not BUILT",
                             cause="executor"))
    else:
        checks.append(_check("build.ghosts_residual", "PASS", 0, 0, "no residual ghosts"))

    # --- Lifecycle.
    if present == 0 and ghosts:
        lifecycle = "GHOST_PLACED"
    elif present == 0:
        lifecycle = "PLANNED"
    elif any(c["status"] == "FAIL" for c in checks) or any(c["status"] == "UNKNOWN" for c in checks):
        lifecycle = "BUILT"
    else:
        lifecycle = "FUNCTIONAL"
    summary = {s: sum(1 for c in checks if c["status"] == s) for s in ("PASS", "FAIL", "UNKNOWN")}
    return {
        "lifecycle": lifecycle,
        "verdict": "PASS" if summary["FAIL"] == 0 and summary["UNKNOWN"] == 0 else "FAIL" if summary["FAIL"] else "UNKNOWN",
        "summary": summary,
        "checks": checks,
        "observed_counts": observed.get("counts") or {},
    }
