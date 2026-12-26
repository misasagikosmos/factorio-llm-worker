"""P6 joint planning tests: power + logistics + transport for a candidate."""

import json
from pathlib import Path

import pytest

from factorio_llm_worker.candidates import generate_mine_candidates
from factorio_llm_worker.joint import plan_mine_joint


def _candidate():
    fixture = json.loads((Path(__file__).parent / "fixtures" / "scenario_iron_532.json").read_text())
    result = generate_mine_candidates(
        resources=fixture["world_snapshot"]["survey_resources"],
        resource_name="iron-ore", output_rate_per_drill=0.5, coverage_target=0.8)
    assert result["selected"] is not None
    return result["selected"]


def _infra(power_dist=120.0, roboport_dist=80.0):
    return {
        "power": {"nearest": {"distance": power_dist, "entry": {"position": {"x": 100.5, "y": -100.5}}}},
        "roboports": {"nearest_powered": {"distance": roboport_dist, "entry": {"position": {"x": 90.5, "y": -90.5}}}},
    }


def test_joint_power_chain_and_local_poles_avoid_drills():
    plan = plan_mine_joint(candidate=_candidate(), infra=_infra(), output_rate_per_drill=0.5)
    assert plan["power_plan"]["kind"] == "pole_chain"
    assert plan["power_plan"]["chain_pole_count"] >= 1
    assert plan["power_plan"]["local_pole_count"] >= 1
    # Local poles never sit on a drill footprint or output tile.
    import math
    cand = _candidate()
    footprints, outputs = set(), set()
    for d in cand["drills"]:
        cx, cy = math.floor(d["position"]["x"]), math.floor(d["position"]["y"])
        footprints |= {(cx + dx, cy + dy) for dx in range(-1, 2) for dy in range(-1, 2)}
    for o in cand["output_tiles"]:
        outputs.add((math.floor(o["x"]), math.floor(o["y"])))
    for pole in plan["power_plan"]["local_poles"]:
        assert (math.floor(pole["x"]), math.floor(pole["y"])) not in footprints
        assert (math.floor(pole["x"]), math.floor(pole["y"])) not in outputs
    assert plan["materials"]["medium-electric-pole"] >= plan["power_plan"]["chain_pole_count"] + plan["power_plan"]["local_pole_count"]


def test_joint_substation_when_close():
    plan = plan_mine_joint(candidate=_candidate(), infra=_infra(power_dist=5.0), output_rate_per_drill=0.5)
    assert plan["power_plan"]["kind"] == "substation_radiation"
    assert plan["materials"]["substation"] == 1


def test_joint_logistics_frog_hop_and_covered():
    plan = plan_mine_joint(candidate=_candidate(), infra=_infra(roboport_dist=80.0), construction_radius=45.0)
    assert plan["logistics_plan"]["kind"] == "frog_hop"
    assert plan["logistics_plan"]["roboports_to_bridge"] >= 1
    plan2 = plan_mine_joint(candidate=_candidate(), infra=_infra(roboport_dist=30.0), construction_radius=45.0)
    assert plan2["logistics_plan"]["kind"] == "covered"


def test_joint_transport_collectors_trunks_and_sink():
    cand = _candidate()
    plan = plan_mine_joint(candidate=cand, infra=_infra(), output_rate_per_drill=0.5)
    assert plan["transport_plan"]["collector_count"] == len(cand["drills"])
    assert plan["transport_plan"]["trunks"]["count"] >= 2
    assert plan["transport_plan"]["trunks"]["dual_side_feed"] is True
    assert len(plan["transport_plan"]["trunks"]["lines"]) == plan["transport_plan"]["trunks"]["count"]
    assert "sink" in plan["transport_plan"]
    # Belt materials count unique tiles: collector runs / connector may
    # overlap trunk tiles, so the union is <= the naive sum (and
    # joint_to_items must reproduce exactly this count).
    from factorio_llm_worker.joint import joint_to_items as _jti
    assert plan["materials"]["express-transport-belt"] == sum(1 for it in _jti(cand, plan) if it["name"] == "express-transport-belt")
    assert plan["materials"]["express-transport-belt"] <= plan["transport_plan"]["collector_belts"] + sum(line["belts"] for line in plan["transport_plan"]["trunks"]["lines"]) + len(plan["transport_plan"]["connector"])


def test_joint_trunk_pairs_scale_with_output_rate():
    plan = plan_mine_joint(candidate=_candidate(), infra=_infra(), output_rate_per_drill=10.0, belt_throughput=45.0)
    assert plan["transport_plan"]["trunks"]["pairs"] >= 2


def test_joint_no_infra_and_shortfalls():
    plan = plan_mine_joint(candidate=_candidate(), infra=None, inventory={"electric-mining-drill": 1})
    assert any("no infra survey" in w for w in plan["warnings"])
    assert plan["shortfalls"]["electric-mining-drill"] > 0


def test_joint_hop_and_sink_have_dedicated_poles():
    import math
    from factorio_llm_worker.joint import joint_to_items
    cand = _candidate()
    plan = plan_mine_joint(candidate=cand, infra=_infra(roboport_dist=80.0), construction_radius=45.0, output_rate_per_drill=0.5)
    assert plan["logistics_plan"]["kind"] == "frog_hop"
    hops = plan["logistics_plan"]["positions"]
    hop_poles = plan["power_plan"].get("hop_poles") or []
    assert len(hop_poles) == len(hops)
    for pole in hop_poles:
        assert any(2 <= max(abs(math.floor(pole["x"]) - math.floor(h["x"])),
                            abs(math.floor(pole["y"]) - math.floor(h["y"]))) <= 3 for h in hops)
    sink_pole = plan["power_plan"].get("sink_pole")
    assert sink_pole is not None
    ins = plan["transport_plan"]["sink"]["inserter"]["position"]
    assert max(abs(math.floor(sink_pole["x"]) - math.floor(ins["x"])),
               abs(math.floor(sink_pole["y"]) - math.floor(ins["y"]))) <= 3
    # materials and items include the dedicated poles
    assert plan["materials"]["medium-electric-pole"] == len(plan["power_plan"]["local_poles"]) + len(plan["power_plan"].get("chain_poles") or [])
    items = joint_to_items(cand, plan)
    assert len([it for it in items if it["name"] == "medium-electric-pole"]) == plan["materials"]["medium-electric-pole"]


def test_joint_empty_candidate_raises():
    with pytest.raises(ValueError):
        plan_mine_joint(candidate={"drills": []})


def test_joint_every_drill_within_pole_supply_radius():
    import math
    cand = _candidate()
    plan = plan_mine_joint(candidate=cand, infra=_infra(), output_rate_per_drill=0.5)
    poles = plan["power_plan"]["local_poles"]
    for dr in cand["drills"]:
        assert any(math.hypot(p["x"] - dr["position"]["x"], p["y"] - dr["position"]["y"]) <= 3.0 for p in poles), dr


def test_joint_chain_spacing_stays_under_connection_distance():
    import math
    plan = plan_mine_joint(candidate=_candidate(), infra=_infra(power_dist=120.0), output_rate_per_drill=0.5)
    chain = plan["power_plan"]["chain_poles"]
    assert chain
    for a, b in zip(chain, chain[1:]):
        # Nudging a chain pole out of a hop collision zone (Chebyshev 2)
        # can stretch one gap to ~8.8; still safely under the 9.0
        # connection distance (pitfall AD-1 was >9.0 after rounding).
        assert math.hypot(a["x"] - b["x"], a["y"] - b["y"]) <= 8.9


def test_joint_collectors_reach_trunks_and_flow_to_sink():
    cand = _candidate()
    plan = plan_mine_joint(candidate=cand, infra=_infra(), output_rate_per_drill=0.5)
    transport = plan["transport_plan"]
    # Trunk lines all flow the same way (toward the sink end).
    dirs = {line["direction"] for line in transport["trunks"]["lines"]}
    assert len(dirs) == 1
    # Every collector routes (BFS) to a trunk; run starts at the output tile.
    assert all(c["connected"] and c["run"] and c["run"][0]["position"] == c["output"] for c in transport["collectors"])
    # Sink: end connector gathers every seam line; inserter faces the belt.
    sink = transport["sink"]
    assert sink["belt_end_direction"] == (8 if transport["trunks"]["long_axis"] == "x" else 4)  # connector runs perpendicular
    assert len(transport["connector"]) >= 1
    assert sink["inserter"]["direction"] in (0, 4, 8, 12)


def test_joint_to_items_covers_seam_lines_and_sink():
    from factorio_llm_worker.joint import joint_to_items
    cand = _candidate()
    plan = plan_mine_joint(candidate=cand, infra=_infra(), output_rate_per_drill=0.5)
    items = joint_to_items(cand, plan)
    names = {}
    for it in items:
        names[it["name"]] = names.get(it["name"], 0) + 1
    assert names["electric-mining-drill"] == len(cand["drills"])
    # Belt count matches the planned materials exactly.
    assert names["express-transport-belt"] == plan["materials"]["express-transport-belt"]
    # Every seam trunk line has belts spanning its range (minus footprints).
    import math
    belt_tiles = {(math.floor(it["position"]["x"]), math.floor(it["position"]["y"])) for it in items if it["name"] == "express-transport-belt"}
    splitter_tiles = {tuple(t) for sp in plan["transport_plan"]["merge_splitters"] for t in sp["footprint_tiles"]}
    for line in plan["transport_plan"]["trunks"]["lines"]:
        present = sum(1 for k in range(line["from"], line["to"] + 1)
                      if ((k, line["fixed"]) if line["axis"] == "x" else (line["fixed"], k)) in belt_tiles)
        expected = line["belts"] - sum(1 for k in range(line["from"], line["to"] + 1)
                                      if ((k, line["fixed"]) if line["axis"] == "x" else (line["fixed"], k)) in splitter_tiles)
        assert present == expected


def test_joint_fixture_all_collectors_connected_with_5x5_mining():
    # Regression: mining_area=5 (not footprint) + footprint+2 centre
    # separation leaves 2-tile alleys; every collector must reach the sink.
    cand = _candidate()
    assert cand["metrics"]["coverage"] >= 0.9
    plan = plan_mine_joint(candidate=cand, infra=_infra(), output_rate_per_drill=0.5)
    assert all(c["connected"] for c in plan["transport_plan"]["collectors"])
    # Poles never share a tile with a planned belt.
    import math
    belt_tiles = {(math.floor(b["position"]["x"]), math.floor(b["position"]["y"]))
                  for c in plan["transport_plan"]["collectors"] for b in c["run"]}
    for pole in plan["power_plan"]["local_poles"]:
        assert (math.floor(pole["x"]), math.floor(pole["y"])) not in belt_tiles


def test_joint_frog_hop_spacing_keeps_hops_inside_radius():
    # Regression (live 2026-12-25): a hop at exactly construction_radius
    # landed 55.005 from the powered roboport -> isolated logistic
    # network, construction stalled. Hops must step at radius - 1.
    import math
    plan = plan_mine_joint(candidate=_candidate(), infra=_infra(roboport_dist=80.0), construction_radius=45.0)
    assert plan["logistics_plan"]["kind"] == "frog_hop"
    entry = _infra(roboport_dist=80.0)["roboports"]["nearest_powered"]["entry"]["position"]
    prev = entry
    for hop in plan["logistics_plan"]["positions"]:
        assert math.hypot(hop["x"] - prev["x"], hop["y"] - prev["y"]) <= 44.5  # snapped to tile centres; still < radius 45 with margin
        prev = hop


def test_joint_hop_and_chain_poles_avoid_drill_footprints():
    # Regression (live 2026-12-25): frog-hop roboport landed on a drill
    # footprint (3x3 vs 3x3) and a chain pole snapped onto a belt tile.
    # Hops must keep a free 3x3; chain poles must not sit on footprints.
    import math
    cand = _candidate()
    footprints, outputs = set(), set()
    for d in cand["drills"]:
        cx, cy = math.floor(d["position"]["x"]), math.floor(d["position"]["y"])
        footprints |= {(cx + dx, cy + dy) for dx in (-1, 0, 1) for dy in (-1, 0, 1)}
    for o in cand["output_tiles"]:
        outputs.add((math.floor(o["x"]), math.floor(o["y"])))
    plan = plan_mine_joint(candidate=cand, infra=_infra(power_dist=120.0, roboport_dist=80.0), output_rate_per_drill=0.5)
    for pole in plan["power_plan"].get("chain_poles") or []:
        assert (math.floor(pole["x"]), math.floor(pole["y"])) not in footprints
        assert (math.floor(pole["x"]), math.floor(pole["y"])) not in outputs
    for hop in plan["logistics_plan"].get("positions") or []:
        hx, hy = math.floor(hop["x"]), math.floor(hop["y"])
        assert all((hx + dx, hy + dy) not in footprints for dx in (-1, 0, 1) for dy in (-1, 0, 1))
        assert (hx, hy) not in outputs


def test_joint_connector_detours_sink_side_only():
    # Regression (live 2026-12-25, pitfall AE-4): the connector BFS used
    # to detour north over the collector-entry row. Those tiles are
    # southbound collector belts (first-added wins in joint_to_items),
    # so a northbound connector belt fed a belt sending items straight
    # back -- and the (535,-63) belt ended up with out=0 behind a drill
    # footprint, backing the whole west side up. Connector must stay
    # on the sink side, be a contiguous path, and every belt's
    # direction must match the step to the next belt.
    import math
    cand = _candidate()
    plan = plan_mine_joint(candidate=cand, infra=_infra(power_dist=120.0, roboport_dist=80.0), output_rate_per_drill=0.5)
    conn = plan["transport_plan"]["connector"]
    assert conn, "connector must be present"
    tiles = [(math.floor(b["position"]["x"]), math.floor(b["position"]["y"])) for b in conn]
    assert len(tiles) == len(set(tiles)), "connector tiles must be unique"
    xs = [math.floor(d["position"]["x"]) for d in cand["drills"]]
    ys = [math.floor(d["position"]["y"]) for d in cand["drills"]]
    long_x = max(xs) - min(xs) > max(ys) - min(ys)
    for tx, ty in tiles:
        if long_x:
            assert tx >= max(xs) + 1, "connector detoured west of the connector column"
        else:
            assert ty >= max(ys) + 1, "connector detoured north of the connector row"
    step_dir = {(1, 0): 4, (-1, 0): 12, (0, 1): 8, (0, -1): 0}
    for a, b, belt in zip(tiles, tiles[1:], conn):
        assert (b[0] - a[0], b[1] - a[1]) in step_dir, f"connector path jumps {a} -> {b}"
        assert belt["direction"] == step_dir[(b[0] - a[0], b[1] - a[1])], f"belt at {a} direction does not match next tile {b}"


def test_joint_dual_side_feed_and_lane_capacity():
    # Regression (live 2026-12-25): single-sided feed saturated the
    # connector at 22.0/22.5 (97.8%). Collectors must feed from both
    # sides of the connector row, every entry must land on a real
    # connector belt, and per-lane load must stay within lane_capacity.
    import math
    plan = plan_mine_joint(candidate=_candidate(), infra=_infra(), output_rate_per_drill=0.5, belt_throughput=45.0, lanes=2)
    tp = plan["transport_plan"]["throughput"]
    assert tp["lane_capacity"] == 22.5
    assert tp["single_side_capacity"] == 22.5
    assert tp["dual_side_capacity"] == 45.0
    assert tp["capacity_ok"] is True
    assert tp["max_connector_lane_load"] <= tp["lane_capacity"]
    # Entry kinds are recorded from the ACTUAL last step into the trunk
    # (P1): far entries must go around the continuous trunk line, so a
    # small fixture may legitimately have near+axial only; what must
    # hold is that near entries exist and no entry is mislabelled.
    assert tp["feed_split"]["near"] > 0
    assert tp["entry_kinds"], "collectors must record entry_kind"
    assert tp["max_lane_utilization"] is not None and tp["max_lane_utilization"] <= 1.0
    conn_tiles = {(math.floor(b["position"]["x"]), math.floor(b["position"]["y"])) for b in plan["transport_plan"]["connector"]}
    trunk_tiles = set()
    for line in plan["transport_plan"]["trunks"]["lines"]:
        for k in range(line["from"], line["to"] + 1):
            trunk_tiles.add((k, line["fixed"]) if line["axis"] == "x" else (line["fixed"], k))
    # Every collector feeds a trunk line (primary) or, as fallback, the connector.
    assert all(c["connected"] and c["entry_tile"] in (trunk_tiles | conn_tiles) for c in plan["transport_plan"]["collectors"])
    # Trunk lane loads stay within single-lane capacity, and both trunks
    # actually carry collectors (no dead trunk lines).
    for _loads in tp["trunk_lane_loads"].values():
        assert _loads["peak_lane_load"] <= tp["lane_capacity"]
        assert _loads["count"] >= 1
    step_dir = {(1, 0): 4, (-1, 0): 12, (0, 1): 8, (0, -1): 0}
    for c in plan["transport_plan"]["collectors"]:
        assert c["connected"] and c["entry_tile"] in (trunk_tiles | conn_tiles), c
        last = c["run"][-1]
        last_tile = (math.floor(last["position"]["x"]), math.floor(last["position"]["y"]))
        assert last["direction"] == step_dir[(c["entry_tile"][0] - last_tile[0], c["entry_tile"][1] - last_tile[1])], c


def test_joint_collectors_never_cross_trunk_perpendicularly():
    # Regression (2026-12-25): collector runs crossing a trunk line
    # perpendicularly lost their direction in joint_to_items (trunk
    # belts are added first). Runs may only ride trunk tiles in the
    # trunk direction, never enter/leave one otherwise.
    import math
    plan = plan_mine_joint(candidate=_candidate(), infra=_infra(), output_rate_per_drill=0.5)
    trunk_flow = 4 if plan["transport_plan"]["trunks"]["long_axis"] == "x" else 8
    trunk_tiles = set()
    for line in plan["transport_plan"]["trunks"]["lines"]:
        for k in range(line["from"], line["to"] + 1):
            trunk_tiles.add((k, line["fixed"]) if line["axis"] == "x" else (line["fixed"], k))
    for c in plan["transport_plan"]["collectors"]:
        for b in c["run"]:
            if (math.floor(b["position"]["x"]), math.floor(b["position"]["y"])) in trunk_tiles:
                assert b["direction"] == trunk_flow, c


def test_joint_poles_avoid_hop_collision_zone():
    # Regression (live 2026-12-25): chain/local poles inside a hop
    # roboport's 4x4 box destroyed the hop ghost and stranded the far
    # half. The box spans tiles hx-1..hx+2 x hy-1..hy+2 (centre .5);
    # ring-2 tiles west/north are outside it and safe -- dedicated
    # hop_poles live there so the hop is powered (see
    # test_joint_hop_and_sink_have_dedicated_poles).
    import math
    plan = plan_mine_joint(candidate=_candidate(), infra=_infra(power_dist=120.0, roboport_dist=80.0), output_rate_per_drill=0.5)
    hops = plan["logistics_plan"].get("positions") or []
    assert hops
    poles = plan["power_plan"].get("local_poles", []) + plan["power_plan"].get("chain_poles", [])
    for hop in hops:
        hx, hy = math.floor(hop["x"]), math.floor(hop["y"])
        for p in poles:
            assert not (hx - 1 <= math.floor(p["x"]) <= hx + 2 and hy - 1 <= math.floor(p["y"]) <= hy + 2), (hop, p)


def test_joint_collectors_avoid_sink_inserter_and_chest_tiles():
    # Regression (live 2026-12-25): a far collector corridor stepped
    # onto the sink inserter tile; the belt built first, the inserter
    # ghost was lost and the connector end looped back into the corridor.
    import math
    plan = plan_mine_joint(candidate=_candidate(), infra=_infra(), output_rate_per_drill=0.5)
    sink = plan["transport_plan"]["sink"]
    forbidden = {(math.floor(sink["inserter"]["position"]["x"]), math.floor(sink["inserter"]["position"]["y"])),
                 (math.floor(sink["chest"]["position"]["x"]), math.floor(sink["chest"]["position"]["y"]))}
    for c in plan["transport_plan"]["collectors"]:
        for b in c["run"]:
            assert (math.floor(b["position"]["x"]), math.floor(b["position"]["y"])) not in forbidden, c
    from factorio_llm_worker.joint import joint_to_items
    items = joint_to_items(_candidate(), plan)
    tiles = [(it["position"]["x"], it["position"]["y"]) for it in items]
    assert len(tiles) == len(set(tiles))


def test_joint_high_output_flags_lane_overload():
    # 10/s per drill cannot fit in one lane (22.5/s): must be reported,
    # never silently capacity_ok.
    plan = plan_mine_joint(candidate=_candidate(), infra=_infra(), output_rate_per_drill=10.0, belt_throughput=45.0, lanes=2)
    tp = plan["transport_plan"]["throughput"]
    assert tp["capacity_ok"] is False
    assert tp["max_connector_lane_load"] > tp["lane_capacity"] or tp["overloaded_collector_tiles"]
    assert any("transport capacity" in w for w in plan["warnings"])


def test_joint_output_rate_resolves_from_mining_speed_fact():
    from factorio_llm_worker.facts import load_facts
    facts = {f.key: {"value": f.value, "status": f.status} for f in load_facts()}
    plan = plan_mine_joint(candidate=_candidate(), infra=_infra(), facts=facts)
    by_key = {a["key"]: a for a in plan["assumptions"]}
    assert by_key["drill.electric-mining-drill.mining_speed"]["source"] == "fact"
    assert plan["transport_plan"]["throughput"]["output_rate_per_drill"] == 0.5


def test_joint_sink_is_steel_chest_not_logistics_chest():
    # User feedback 2026-12-25: sink must be a steel-chest passive buffer
    # feeding the rail loading station, not a storage/logistics chest.
    plan = plan_mine_joint(candidate=_candidate(), infra=_infra(), output_rate_per_drill=0.5)
    sink = plan["transport_plan"]["sink"]
    assert sink["chest"]["name"] == "steel-chest"
    assert plan["materials"]["steel-chest"] == 1
    assert "storage-chest" not in plan["materials"]
    from factorio_llm_worker.joint import joint_to_items
    assert sum(1 for it in joint_to_items(_candidate(), plan) if it["name"] == "steel-chest") == 1


def test_joint_merge_splitters_paused():
    # P0 (2026-12-26): automatic merge-splitter generation is paused.
    # Grouping logical runs by entry_tile assumed >= 2 physical inputs,
    # but shared corridors meant a single physical input, so the
    # per-lane halving was fictional. Entry-port distribution (P1) is
    # the fix; no splitter may be generated until then.
    plan = plan_mine_joint(candidate=_candidate(), infra=_infra(), output_rate_per_drill=0.5)
    assert plan["transport_plan"]["merge_splitters"] == []
    assert plan["transport_plan"]["throughput"]["merge_splitter_count"] == 0
    assert "express-splitter" not in plan["materials"]
    from factorio_llm_worker.joint import joint_to_items
    items = joint_to_items(_candidate(), plan)
    assert sum(1 for it in items if it["name"] == "express-splitter") == 0
    assert sum(1 for it in items if it["name"] == "express-transport-belt") == plan["materials"]["express-transport-belt"]


def test_joint_entry_ports_distributed_and_honest():
    # P1 regression: entries must be distributed along the trunks
    # (not piled at the head), one physical access edge per
    # (entry_tile, entry_kind), and entry_kind must match the actual
    # last step into the trunk.
    import math
    plan = plan_mine_joint(candidate=_candidate(), infra=_infra(), output_rate_per_drill=0.5)
    collectors = plan["transport_plan"]["collectors"]
    assert all(c["connected"] and c["entry_kind"] for c in collectors)
    keys = [(tuple(c["entry_tile"]), c["entry_kind"]) for c in collectors if c["entry_trunk_fixed"] is not None]
    assert len(keys) == len(set(keys)), "duplicate physical access edge"
    entry_tiles = {tuple(c["entry_tile"]) for c in collectors if c["entry_trunk_fixed"] is not None}
    assert len(entry_tiles) >= 8, f"entries piled up: {entry_tiles}"
    trunk_flow = 4 if plan["transport_plan"]["trunks"]["long_axis"] == "x" else 8
    step_dir = {(1, 0): 4, (-1, 0): 12, (0, 1): 8, (0, -1): 0}
    lines = {ln["fixed"]: ln for ln in plan["transport_plan"]["trunks"]["lines"]}
    for c in collectors:
        if c["entry_trunk_fixed"] is None:
            assert c["entry_kind"] in ("connector_near", "connector_far")
            continue
        last = c["run"][-1]
        last_tile = (math.floor(last["position"]["x"]), math.floor(last["position"]["y"]))
        step = (c["entry_tile"][0] - last_tile[0], c["entry_tile"][1] - last_tile[1])
        assert last["direction"] == step_dir[step]
        if c["entry_kind"] == "axial":
            assert step_dir[step] == trunk_flow
        elif c["entry_kind"] in ("near", "far"):
            assert step_dir[step] != trunk_flow, "perpendicular entry mislabelled"
            ln = lines[c["entry_trunk_fixed"]]
            # near = from the drill-bbox side, far = from the outside
            if ln["axis"] == "x":
                near_step = (0, -1) if ln["fixed"] < min(math.floor(d["position"]["y"]) for d in _candidate()["drills"]) else (0, 1)
            else:
                near_step = (-1, 0) if ln["fixed"] < min(math.floor(d["position"]["x"]) for d in _candidate()["drills"]) else (1, 0)
            if c["entry_kind"] == "near":
                assert step == near_step, c
            else:
                assert step == (-near_step[0], -near_step[1]), c


def test_joint_long_y_connector_dual_lane_u_return():
    # P1: long_y connector is dual-lane -- west trunk U-returns from
    # the south, east trunk enters from the north; no single-lane pile.
    import math
    drills = [{"position": {"x": 10.5, "y": y + 0.5}, "direction": 4} for y in (0, 5, 10, 15, 20)]
    outputs = [{"x": 10.5, "y": y - 1.5} for y in (0, 5, 10, 15, 20)]
    cand = {"drills": drills, "output_tiles": outputs}
    plan = plan_mine_joint(candidate=cand, infra=None, output_rate_per_drill=0.5)
    tp = plan["transport_plan"]
    assert tp["trunks"]["long_axis"] == "y"
    assert tp["trunks"]["lines"][0]["fixed"] == 8 and tp["trunks"]["lines"][1]["fixed"] == 12
    ret = tp["connector_return"]
    # Footprints of the y=20 drill cover (9..11, 21), so the connector
    # start retreats to (12, 21) and the U runs east along y=22.
    assert [(math.floor(b["position"]["x"]), math.floor(b["position"]["y"]), b["direction"]) for b in ret] == [
        (8, 21, 8), (8, 22, 4), (9, 22, 4), (10, 22, 4), (11, 22, 4), (12, 22, 0)]
    conn_tiles = [(math.floor(b["position"]["x"]), math.floor(b["position"]["y"])) for b in tp["connector"]]
    assert conn_tiles == [(12, 21)]
    lanes = tp["throughput"]["connector_lane_loads"]
    assert lanes["south"] > 0 and lanes["north"] > 0, lanes
    assert tp["throughput"]["max_connector_lane_load"] <= tp["throughput"]["lane_capacity"]
    assert tp["throughput"]["capacity_ok"] is True
    assert tp["sink"]["inserter"]["position"] == {"x": 13.5, "y": 21.5}
    assert tp["sink"]["inserter"]["direction"] == 12
    from factorio_llm_worker.joint import joint_to_items
    items = joint_to_items(cand, plan)
    assert sum(1 for it in items if it["name"] == "express-transport-belt") == plan["materials"]["express-transport-belt"]
    belt_tiles = {(math.floor(it["position"]["x"]), math.floor(it["position"]["y"])) for it in items if it["name"] == "express-transport-belt"}
    assert {(8, 21), (8, 22), (9, 22), (10, 22), (11, 22), (12, 22), (12, 21)} <= belt_tiles


def test_joint_hops_keep_clearance_from_belts_and_poles():
    # Live 2026-12-25: hop (526.5,-68.5) was eaten by a collector belt
    # row 2.0 tiles away (collision box +-1.7). Final hop positions must
    # keep >= 2.5 tiles from every belt centre and >= 1 tile (Chebyshev)
    # from pole tiles and drill footprints.
    import math
    plan = plan_mine_joint(candidate=_candidate(), infra=_infra(), output_rate_per_drill=0.5)
    hops = plan["logistics_plan"].get("positions") or []
    assert hops
    belt_centres = set()
    for c in plan["transport_plan"]["collectors"]:
        for b in c["run"]:
            belt_centres.add((b["position"]["x"], b["position"]["y"]))
    for line in plan["transport_plan"]["trunks"]["lines"]:
        for k in range(line["from"], line["to"] + 1):
            belt_centres.add(((k + 0.5, line["fixed"] + 0.5) if line["axis"] == "x" else (line["fixed"] + 0.5, k + 0.5)))
    for b in plan["transport_plan"]["connector"]:
        belt_centres.add((b["position"]["x"], b["position"]["y"]))
    pole_tiles = {(math.floor(p["x"]), math.floor(p["y"])) for p in plan["power_plan"].get("local_poles", []) + plan["power_plan"].get("chain_poles", [])}
    for hop in hops:
        for bx, by in belt_centres:
            assert math.hypot(hop["x"] - bx, hop["y"] - by) >= 2.5, (hop, bx, by)
        hx, hy = math.floor(hop["x"]), math.floor(hop["y"])
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                assert (hx + dx, hy + dy) not in pole_tiles, hop


# --- codex-review regressions (2026-12-26): crossing contract, pure
# serializer, feed/discharge validity, verify chain checks.


def test_no_jump_over_empty_midpoint_and_valid_pairs():
    """Every emitted UGB pair must cross an occupied tile: the midpoint is
    trunk/footprint/another placement's tile, never free ground."""
    import math
    from factorio_llm_worker.joint import plan_mine_joint, joint_to_items
    plan = plan_mine_joint(candidate=_candidate(), infra=_infra(), output_rate_per_drill=0.5)
    items = joint_to_items(_candidate(), plan)
    DIRV = {0: (0, -1), 4: (1, 0), 8: (0, 1), 12: (-1, 0)}
    occupied = set()
    for it in items:
        occupied.add((math.floor(it["position"]["x"]), math.floor(it["position"]["y"])))
    for line in plan["transport_plan"]["trunks"]["lines"]:
        for k in range(line["from"], line["to"] + 1):
            occupied.add((k, line["fixed"]) if line["axis"] == "x" else (line["fixed"], k))
    for d in _candidate()["drills"]:
        cx, cy = math.floor(d["position"]["x"]), math.floor(d["position"]["y"])
        for dx in range(-1, 2):
            for dy in range(-1, 2):
                occupied.add((cx + dx, cy + dy))
    for it in items:
        if it.get("type") != "input":
            continue
        dv = DIRV[it["direction"]]
        mid = (math.floor(it["position"]["x"]) + dv[0], math.floor(it["position"]["y"]) + dv[1])
        assert mid in occupied, f"jump over empty midpoint at {mid} (pair {it['position']})"


def test_joint_to_items_is_pure_serializer():
    """Two calls produce identical items; no orphan self-heal/drop warnings."""
    from factorio_llm_worker.joint import plan_mine_joint, joint_to_items
    cand = _candidate()
    plan = plan_mine_joint(candidate=cand, infra=_infra(), output_rate_per_drill=0.5)
    a = joint_to_items(cand, plan)
    b = joint_to_items(cand, plan)
    assert a == b
    assert not any("ug_orphan" in w or "self-heal" in w for w in plan.get("warnings", []))


def test_no_invalid_ug_pairs_in_plan():
    """Post-resolve validation must leave no run_invalid_ug warnings."""
    from factorio_llm_worker.joint import plan_mine_joint
    plan = plan_mine_joint(candidate=_candidate(), infra=_infra(), output_rate_per_drill=0.5)
    assert not any("run_invalid_ug" in w for w in plan.get("warnings", []))
    assert all(c["connected"] for c in plan["transport_plan"]["collectors"])


def _observed_from_plan(cand, plan):
    """Synthesize an all-built inspect payload from a plan."""
    from factorio_llm_worker.joint import joint_to_items
    items = joint_to_items(cand, plan)
    DIRV = {0: (0, -1), 4: (1, 0), 8: (0, 1), 12: (-1, 0)}
    ents = []
    by_key = {(it["position"]["x"], it["position"]["y"]): it for it in items}
    for it in items:
        e = {"name": it["name"], "position": it["position"], "direction": it.get("direction", 0)}
        if it["name"] == "express-underground-belt":
            e["ug_type"] = it.get("type")
            dv = DIRV[it["direction"]]
            mate = (it["position"]["x"] + (2 * dv[0] if it.get("type") == "input" else -2 * dv[0]),
                    it["position"]["y"] + (2 * dv[1] if it.get("type") == "input" else -2 * dv[1]))
            e["ug_mate"] = {"x": mate[0], "y": mate[1]}
        ents.append(e)
    for line in plan["transport_plan"]["trunks"]["lines"]:
        for k in range(line["from"], line["to"] + 1):
            pos = {"x": k + 0.5, "y": line["fixed"] + 0.5} if line["axis"] == "x" else {"x": line["fixed"] + 0.5, "y": k + 0.5}
            ents.append({"name": "express-transport-belt", "position": pos, "direction": line["direction"]})
    for c in plan["transport_plan"]["connector"]:
        ents.append({"name": "express-transport-belt", "position": c["position"], "direction": c["direction"]})
    return {"entities": ents, "census": {}}


def test_verify_chain_checks_pass_on_complete_build():
    from factorio_llm_worker.verify import verify_build
    cand, plan = _candidate(), None
    from factorio_llm_worker.joint import plan_mine_joint
    plan = plan_mine_joint(candidate=cand, infra=_infra(), output_rate_per_drill=0.5)
    obs = _observed_from_plan(cand, plan)
    res = verify_build(candidate=cand, joint_plan=plan, observed=obs)
    rules = {c["rule_id"]: c for c in res["checks"]}
    assert rules["transport.run_chain"]["status"] == "PASS", rules["transport.run_chain"]
    assert rules["transport.ug_mate"]["status"] == "PASS", rules["transport.ug_mate"]


def test_verify_chain_detects_broken_run():
    from factorio_llm_worker.verify import verify_build
    from factorio_llm_worker.joint import plan_mine_joint
    cand = _candidate()
    plan = plan_mine_joint(candidate=cand, infra=_infra(), output_rate_per_drill=0.5)
    obs = _observed_from_plan(cand, plan)
    # remove one built belt entity from a collector run -> run_chain FAIL
    for coll in plan["transport_plan"]["collectors"]:
        if len(coll.get("run") or []) > 2:
            victim = coll["run"][1]["position"]
            break
    else:
        raise AssertionError("fixture has no multi-belt run")
    obs["entities"] = [e for e in obs["entities"]
                       if not (e["position"]["x"] == victim["x"] and e["position"]["y"] == victim["y"]
                               and e["name"] != "express-underground-belt")]
    res = verify_build(candidate=cand, joint_plan=plan, observed=obs)
    rules = {c["rule_id"]: c for c in res["checks"]}
    assert rules["transport.run_chain"]["status"] == "FAIL"
