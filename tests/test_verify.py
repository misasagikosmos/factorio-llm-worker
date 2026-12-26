"""P7 post-build verification tests: Expected vs Actual, root-cause attribution."""

import json
from pathlib import Path

from factorio_llm_worker.candidates import generate_mine_candidates
from factorio_llm_worker.joint import plan_mine_joint
from factorio_llm_worker.verify import verify_build


def _candidate():
    fixture = json.loads((Path(__file__).parent / "fixtures" / "scenario_iron_532.json").read_text())
    result = generate_mine_candidates(
        resources=fixture["world_snapshot"]["survey_resources"],
        resource_name="iron-ore", output_rate_per_drill=0.5, coverage_target=0.8)
    assert result["selected"] is not None
    return result["selected"]


def _joint(cand):
    infra = {"power": {"nearest": {"distance": 5.0, "entry": {"position": {"x": 100.5, "y": -100.5}}}},
             "roboports": {"nearest_powered": {"distance": 10.0, "entry": {"position": {"x": 90.5, "y": -90.5}}}}}
    return plan_mine_joint(candidate=cand, infra=infra, output_rate_per_drill=0.5)


def _observed_from(cand, joint, *, drill_status=1, drop_drill_idx=None, ghost_at=None):
    drills, belts, poles = [], [], []
    for i, d in enumerate(cand["drills"]):
        if i == drop_drill_idx:
            continue
        drills.append({"name": "electric-mining-drill", "position": d["position"],
                       "direction": d["direction"], "electric_network_id": 1, "status": drill_status})
    # Collector runs travel through alleys in varying directions; mirror
    # the planned run belts exactly (output tile = first run tile).
    for coll in joint["transport_plan"]["collectors"]:
        for belt in coll.get("run") or []:
            entry = {"name": "express-transport-belt", "position": belt["position"], "direction": belt["direction"]}
            # Mirror real perception: built UGBs report their end type and
            # mate (belt_to_ground_type / underground_belt_neighbour).
            _dv = {0: (0, -1), 4: (1, 0), 8: (0, 1), 12: (-1, 0)}.get(belt.get("direction"))
            if belt.get("underground") == "entry" and _dv:
                entry["name"] = "express-underground-belt"
                entry["ug_type"] = "input"
                entry["ug_mate"] = {"x": belt["position"]["x"] + 2 * _dv[0], "y": belt["position"]["y"] + 2 * _dv[1]}
            elif belt.get("underground") == "exit" and _dv:
                entry["name"] = "express-underground-belt"
                entry["ug_type"] = "output"
                entry["ug_mate"] = {"x": belt["position"]["x"] - 2 * _dv[0], "y": belt["position"]["y"] - 2 * _dv[1]}
            belts.append(entry)
    for belt in joint["transport_plan"].get("connector") or []:
        belts.append({"name": "express-transport-belt", "position": belt["position"], "direction": belt["direction"]})
    for belt in joint["transport_plan"].get("connector_return") or []:
        belts.append({"name": "express-transport-belt", "position": belt["position"], "direction": belt["direction"]})
    # Round-2 advisor: use the REAL handler shape -- the sink inserter and
    # chest land in the 'other' bucket of inspect_build.
    other = []
    _sink = joint["transport_plan"].get("sink") or {}
    for _k in ("inserter", "chest"):
        _it = _sink.get(_k) or {}
        if _it.get("position"):
            other.append({"name": _it.get("name"), "position": _it["position"], "direction": _it.get("direction")})
    for p in joint["power_plan"]["local_poles"]:
        poles.append({"name": "medium-electric-pole", "position": p, "electric_network_id": 1})
    poles.append({"name": "substation", "position": joint["power_plan"]["substation_position"], "electric_network_id": 1})
    footprints = set()
    for dr in cand["drills"]:
        cx, cy = int(dr["position"]["x"] // 1), int(dr["position"]["y"] // 1)
        footprints |= {(cx + dx, cy + dy) for dx in (-1, 0, 1) for dy in (-1, 0, 1)}
    for line in joint["transport_plan"]["trunks"]["lines"]:
        for k in range(line["from"], line["to"] + 1):
            tile = (k, line["fixed"]) if line["axis"] == "x" else (line["fixed"], k)
            if tile in footprints:
                continue
            belts.append({"name": "express-transport-belt",
                          "position": {"x": tile[0] + 0.5, "y": tile[1] + 0.5}, "direction": line["direction"]})
    ghosts = [{"name": "entity-ghost", "position": ghost_at, "ghost_name": "electric-mining-drill"}] if ghost_at else []
    return {"meta": {"truncated": False}, "drills": drills, "belts": belts, "poles": poles,
            "roboports": [], "ghosts": ghosts, "other": other,
            "counts": {"drills": len(drills), "belts": len(belts), "poles": len(poles), "ghosts": len(ghosts)}}


def test_verify_all_good_functional():
    cand, joint = _candidate(), None
    joint = _joint(cand)
    result = verify_build(candidate=cand, joint_plan=joint, observed=_observed_from(cand, joint))
    assert result["lifecycle"] == "FUNCTIONAL" and result["verdict"] == "PASS"
    assert result["summary"]["FAIL"] == 0 and result["summary"]["UNKNOWN"] == 0


def test_verify_missing_drill_with_ghost_is_executor():
    cand = _candidate(); joint = _joint(cand)
    drop = cand["drills"][0]["position"]
    result = verify_build(candidate=cand, joint_plan=joint,
                          observed=_observed_from(cand, joint, drop_drill_idx=0, ghost_at=drop))
    assert result["verdict"] == "FAIL"
    check = next(c for c in result["checks"] if c["rule_id"] == "drills.presence")
    assert check["status"] == "FAIL" and check["cause"] == "executor"


def test_verify_no_power_status_runtime():
    cand = _candidate(); joint = _joint(cand)
    result = verify_build(candidate=cand, joint_plan=joint, observed=_observed_from(cand, joint, drill_status=60))
    assert any(c["rule_id"] == "drills.working" and c["status"] == "FAIL" and c["cause"] == "runtime" for c in result["checks"])
    assert result["lifecycle"] == "BUILT"


def test_verify_unknown_status_never_passes():
    cand = _candidate(); joint = _joint(cand)
    observed = _observed_from(cand, joint)
    for d in observed["drills"]:
        del d["status"]
    result = verify_build(candidate=cand, joint_plan=joint, observed=observed)
    assert result["verdict"] == "UNKNOWN" and result["summary"]["UNKNOWN"] > 0


def test_verify_truncated_is_unknown_perception():
    cand = _candidate(); joint = _joint(cand)
    observed = _observed_from(cand, joint); observed["meta"]["truncated"] = True
    result = verify_build(candidate=cand, joint_plan=joint, observed=observed)
    assert any(c["rule_id"] == "inspect.truncated" and c["cause"] == "perception" for c in result["checks"])


def test_verify_collector_run_wrong_direction_fails():
    cand = _candidate(); joint = _joint(cand)
    observed = _observed_from(cand, joint)
    first = joint["transport_plan"]["collectors"][0]["run"][0]
    for b in observed["belts"]:
        if b["position"] == first["position"]:
            b["direction"] = (first["direction"] + 4) % 16
    result = verify_build(candidate=cand, joint_plan=joint, observed=observed)
    check = next(c for c in result["checks"] if c["rule_id"] == "transport.collector_runs")
    assert check["status"] == "FAIL" and check["cause"] == "executor"


def test_verify_trunk_splitter_footprint_tiles_exempt():
    cand = _candidate()
    joint = _joint(cand)
    obs = _observed_from(cand, joint)
    # Merge splitters are paused (P0, 2026-12-26): the plan must have
    # none, and the trunk checks must pass without any footprint
    # exemption. (The exemption path in verify.py stays for plans that
    # do carry splitters.)
    splitter_tiles = set()
    for sp in joint["transport_plan"].get("merge_splitters") or []:
        for ft in sp.get("footprint_tiles") or []:
            splitter_tiles.add(tuple(ft))
    assert not splitter_tiles, "merge splitters must be paused"
    result = verify_build(candidate=cand, joint_plan=joint, observed=obs)
    trunk_checks = [c for c in result["checks"] if c["rule_id"].startswith("transport.trunk.")]
    assert trunk_checks and all(c["status"] == "PASS" for c in trunk_checks)


def test_verify_poles_outside_scan_area_not_missing():
    cand = _candidate()
    infra = {"power": {"nearest": {"distance": 120.0, "entry": {"position": {"x": 100.5, "y": -100.5}}}},
             "roboports": {"nearest_powered": {"distance": 10.0, "entry": {"position": {"x": 90.5, "y": -90.5}}}}}
    joint = plan_mine_joint(candidate=cand, infra=infra, output_rate_per_drill=0.5)
    assert joint["power_plan"]["kind"] == "pole_chain"
    # _observed_from assumes a substation plan; build the observed census
    # manually with only the local poles (chain poles unscanned).
    obs = {"meta": {"truncated": False}, "drills": [], "belts": [], "poles": [],
           "roboports": [], "ghosts": [], "other": [], "counts": {}}
    for d in cand["drills"]:
        obs["drills"].append({"name": "electric-mining-drill", "position": d["position"],
                              "direction": d["direction"], "electric_network_id": 1, "status": 1})
    for p in joint["power_plan"]["local_poles"]:
        obs["poles"].append({"name": "medium-electric-pole", "position": p, "electric_network_id": 1})
    # Restrict the scan area to the drill bbox: chain poles outside it
    # are unscanned, not missing.
    xs = [d["position"]["x"] for d in cand["drills"]]
    ys = [d["position"]["y"] for d in cand["drills"]]
    obs["meta"]["area"] = {"left_top": {"x": int(min(xs)) - 2, "y": int(min(ys)) - 2},
                           "right_bottom": {"x": int(max(xs)) + 3, "y": int(max(ys)) + 3}}
    result = verify_build(candidate=cand, joint_plan=joint, observed=obs)
    pole_check = next(c for c in result["checks"] if c["rule_id"] == "power.poles")
    assert pole_check["status"] == "PASS", pole_check
