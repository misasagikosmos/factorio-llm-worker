"""Multi-candidate mine generation + deterministic scoring (P2).

Generator / Validator / Scorer are separated: this module enumerates
layout strategies, re-validates each with the independent validator
(validation.evaluate_coverage), and scores only on measured metrics.
Hard constraints (coverage, output-tile conflicts, throughput) cannot
be offset by a high score; when nothing is feasible the result is
NO_FEASIBLE_PLAN, and when evidence is missing it is
INSUFFICIENT_EVIDENCE -- never a silently accepted bad plan.

Strategies differ in drill spacing along the long axis and between rows:
  edge_fill  - two rows on the long edges (the old single strategy)
  grid       - full sweep, one-tile corridors in both directions
  dense_rows - drills adjacent along each row, one-tile corridor between rows
  packed     - drills adjacent in both directions (max coverage, but drill
               outputs land inside the next row: structurally infeasible)
"""

from __future__ import annotations

import math
from typing import Any

from mcp.server.mcpserver.exceptions import ToolError

from .point_layout import generate_point_layout
from .tools.planning import _drill_rows, _output_tiles, _pick_resource, _extract_resources, _pos, plan_mine
from .validation import evaluate_coverage, _covered_tiles, count_ineffective_drills

STRATEGIES: dict[str, dict[str, Any]] = {
    "edge_fill": {"edge_only": True, "along_step": None, "perp_step": None},
    "grid": {"edge_only": False, "along_step": "footprint+1", "perp_step": "footprint+1"},
    "dense_rows": {"edge_only": False, "along_step": "footprint", "perp_step": "footprint+1"},
    "packed": {"edge_only": False, "along_step": "footprint", "perp_step": "footprint"},
    # P5: point-driven greedy set-cover over resource tiles (not bbox sweep).
    "point_greedy": {"point_driven": True},
}

DEFAULT_WEIGHTS = {"coverage": 100.0, "weighted": 50.0, "efficiency": 10.0, "throughput_penalty": 50.0}


def _step(value: str, footprint: int) -> int:
    return footprint + 1 if value == "footprint+1" else footprint


def _layout_rows(bbox: dict[str, Any], footprint: int, *, along_step: int, perp_step: int, edge_only: bool) -> list[dict[str, Any]]:
    """Rows along the long axis; drills face the nearest long edge (16-step)."""
    left, top = bbox["left_top"]["x"], bbox["left_top"]["y"]
    right, bottom = bbox["right_bottom"]["x"], bbox["right_bottom"]["y"]
    half = footprint / 2.0
    rows: list[dict[str, Any]] = []
    if right - left >= bottom - top:
        # Long axis = x: along positions sweep x; perp positions sweep y.
        perp_positions = [top + half, bottom - half] if edge_only else []
        if not edge_only:
            y = top + half
            while y + half <= bottom + 1e-9:
                perp_positions.append(y)
                y += perp_step
        for y in perp_positions:
            direction = 8 if y <= (top + bottom) / 2 else 0
            positions = []
            x = left + half
            while x + half <= right + 1e-9:
                positions.append(_pos(x, y))
                x += along_step
            if positions:
                rows.append({"edge": "north" if direction == 8 else "south", "direction": direction, "positions": positions})
    else:
        perp_positions = [left + half, right - half] if edge_only else []
        if not edge_only:
            x = left + half
            while x + half <= right + 1e-9:
                perp_positions.append(x)
                x += perp_step
        for x in perp_positions:
            direction = 4 if x <= (left + right) / 2 else 12
            positions = []
            y = top + half
            while y + half <= bottom + 1e-9:
                positions.append(_pos(x, y))
                y += along_step
            if positions:
                rows.append({"edge": "west" if direction == 4 else "east", "direction": direction, "positions": positions})
    return rows


def _output_tile_conflicts(drills: list[dict[str, Any]], outputs: list[dict[str, Any]], footprint: int) -> int:
    """Output tiles landing inside any drill footprint are unbuildable."""
    covered = _covered_tiles(drills, footprint)
    return sum(1 for o in outputs if (math.floor(o["x"]), math.floor(o["y"])) in covered)


def score_candidate(metrics: dict[str, Any], *, weights: dict[str, float] | None = None) -> float:
    """Deterministic score from measured metrics only (no self-reported values)."""
    w = {**DEFAULT_WEIGHTS, **(weights or {})}
    for key, value in w.items():
        if not isinstance(value, (int, float)) or isinstance(value, bool) or value < 0:
            raise ToolError(f"scoring weight {key!r} must be a non-negative number")
    coverage = metrics.get("coverage") or 0.0
    weighted = metrics.get("weighted_coverage") or 0.0
    drills = max(1, metrics.get("drills") or 1)
    throughput_ratio = metrics.get("throughput_ratio")
    penalty = w["throughput_penalty"] * max(0.0, throughput_ratio - 1.0) if throughput_ratio is not None else 0.0
    return w["coverage"] * coverage + w["weighted"] * weighted + w["efficiency"] * (coverage / drills) - penalty


def _hard_constraints(
    check_results: list[dict[str, Any]],
    *,
    output_tile_conflicts: int,
    throughput_ratio: float | None,
    ineffective_drills: int | None = None,
) -> list[dict[str, Any]]:
    constraints: list[dict[str, Any]] = []
    for check in check_results:
        constraints.append({"rule_id": check["rule_id"], "status": check["status"], "actual": check["actual"], "required": check["required"]})
    constraints.append({
        "rule_id": "structural.output_tiles_free",
        "status": "PASS" if output_tile_conflicts == 0 else "FAIL",
        "actual": output_tile_conflicts, "required": 0,
    })
    if ineffective_drills is None:
        constraints.append({
            "rule_id": "structural.drills_on_resource",
            "status": "UNKNOWN", "actual": None, "required": 0,
        })
    else:
        constraints.append({
            "rule_id": "structural.drills_on_resource",
            "status": "PASS" if ineffective_drills == 0 else "FAIL",
            "actual": ineffective_drills, "required": 0,
        })
    if throughput_ratio is not None:
        constraints.append({
            "rule_id": "performance.throughput_within_dual_trunk",
            "status": "PASS" if throughput_ratio <= 1.0 else "FAIL",
            "actual": throughput_ratio, "required": 1.0,
        })
    return constraints


def generate_mine_candidates(
    *,
    resources: Any,
    terrain: dict[str, Any] | None = None,
    infra: dict[str, Any] | None = None,
    resource_name: str | None = None,
    drill_name: str = "electric-mining-drill",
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
    strategies: list[str] | None = None,
    weights: dict[str, float] | None = None,
) -> dict[str, Any]:
    """Enumerate layout strategies, validate each independently, score, select.

    Infra/power/logistics plans are identical across candidates (they depend
    only on the infra survey), so they are taken from one base plan_mine call;
    only layout-dependent fields are regenerated per candidate.
    """
    selected_strategies = list(strategies or STRATEGIES)
    for name in selected_strategies:
        if name not in STRATEGIES:
            raise ToolError(f"unknown strategy {name!r}; known: {sorted(STRATEGIES)}")
    base = plan_mine(
        resources=resources, terrain=terrain, infra=infra, resource_name=resource_name,
        drill_name=drill_name, mining_area=mining_area, belt_name=belt_name, belt_throughput=belt_throughput,
        lanes=lanes,
        output_rate_per_drill=output_rate_per_drill, substation_radius=substation_radius,
        pole_spacing=pole_spacing, construction_radius=construction_radius,
        inventory=inventory, resource_points=resource_points,
        coverage_target=coverage_target, facts=facts,
    )
    by_key = {a["key"]: a for a in base["assumptions"]}
    footprint = int(by_key[f"{drill_name}.footprint"]["value"])
    mining_area_value = int(by_key[f"{drill_name}.mining_area"]["value"])
    belt_rate = float(by_key[f"{belt_name}.throughput"]["value"])
    # Two single-sided trunk lines carry 2 * lane_capacity = belt_rate
    # in total (each line uses one lane), not 2 * belt_rate.
    resource = _pick_resource(_extract_resources(resources), resource_name)
    bbox = resource["bbox"]
    points: list[dict[str, Any]] | None = resource_points
    if points is None and isinstance(resources, dict) and isinstance(resources.get("list"), list):
        points = [p for p in resources["list"] if isinstance(p, dict)]
    truncated = bool(isinstance(resources, dict) and isinstance(resources.get("meta"), dict) and resources["meta"].get("truncated"))

    candidates: list[dict[str, Any]] = []
    for name in selected_strategies:
        spec = STRATEGIES[name]
        if spec.get("point_driven"):
            if truncated or not points:
                drills, outputs, span = [], [], 0
            else:
                layout = generate_point_layout(
                    points, footprint=footprint, mining_area=mining_area_value,
                    resource_name=resource.get("name"))
                drills = [{"name": drill_name, **d} for d in layout["drills"]]
                outputs = layout["output_tiles"]
                per_direction: dict[int, int] = {}
                for d in drills:
                    per_direction[d["direction"]] = per_direction.get(d["direction"], 0) + 1
                span = max(per_direction.values(), default=0)
        elif spec["edge_only"]:
            rows = _drill_rows(bbox, footprint)
            drills = [{"name": drill_name, "position": p, "direction": row["direction"]} for row in rows for p in row["positions"]]
            outputs = _output_tiles(rows, footprint)
            span = max((len(row["positions"]) for row in rows), default=0)
        else:
            rows = _layout_rows(
                bbox, footprint,
                along_step=_step(spec["along_step"], footprint),
                perp_step=_step(spec["perp_step"], footprint),
                edge_only=False,
            )
            drills = [{"name": drill_name, "position": p, "direction": row["direction"]} for row in rows for p in row["positions"]]
            outputs = _output_tiles(rows, footprint)
            span = max((len(row["positions"]) for row in rows), default=0)
        check_results = evaluate_coverage(
            resource_points=points, drills=drills, footprint=footprint, mining_area=mining_area_value,
            resource_name=resource.get("name"), coverage_target=coverage_target, truncated=truncated,
        )
        by_rule = {c["rule_id"]: c for c in check_results}
        conflicts = _output_tile_conflicts(drills, outputs, footprint)
        ineffective = None if truncated else count_ineffective_drills(points, drills, mining_area_value, resource_name=resource.get("name"))
        throughput_ratio = None
        if output_rate_per_drill is not None and belt_rate > 0:
            throughput_ratio = (len(drills) * output_rate_per_drill) / belt_rate
        metrics = {
            "coverage": by_rule.get("resource.coverage", {}).get("actual"),
            "weighted_coverage": by_rule.get("resource.weighted_coverage", {}).get("actual"),
            "drills": len(drills),
            "output_tile_conflicts": conflicts,
            "ineffective_drills": ineffective,
            "throughput_ratio": throughput_ratio,
        }
        hard = _hard_constraints(check_results, output_tile_conflicts=conflicts, throughput_ratio=throughput_ratio, ineffective_drills=ineffective)
        feasible = all(c["status"] == "PASS" for c in hard) and len(drills) > 0
        candidate = {
            "strategy": name,
            "dry_run": True,
            "drills": drills,
            "output_tiles": outputs,
            "collector_belts": {"count": len(drills), "name": belt_name, "one_per_output": True},
            "trunks": {"count": 2, "belts_each": span, "long_axis": "x" if bbox["right_bottom"]["x"] - bbox["left_top"]["x"] >= bbox["right_bottom"]["y"] - bbox["left_top"]["y"] else "y", "dual_side_feed": True},
            "materials": {drill_name: len(drills), belt_name: len(drills) + 2 * span},
            "check_results": check_results,
            "hard_constraints": hard,
            "metrics": metrics,
            "feasible": feasible,
            "score": score_candidate(metrics, weights=weights),
            "power_plan": base["power_plan"],
            "logistics_plan": base["logistics_plan"],
            "rails_plan": base["rails_plan"],
            "assumptions": base["assumptions"],
            "fact_summary": base["fact_summary"],
        }
        candidates.append(candidate)

    feasible_candidates = [c for c in candidates if c["feasible"]]
    if any(c["check_results"] and all(r["status"] == "UNKNOWN" for r in c["check_results"]) for c in candidates) and not feasible_candidates:
        status = "INSUFFICIENT_EVIDENCE"
        selected = None
    elif not feasible_candidates:
        status = "NO_FEASIBLE_PLAN"
        selected = None
    else:
        status = "OK"
        selected = max(
            feasible_candidates,
            key=lambda c: (c["score"], c["metrics"]["coverage"] or 0.0, -c["metrics"]["drills"], c["strategy"]),
        )
    return {
        "dry_run": True,
        "status": status,
        "coverage_target": coverage_target,
        "candidates": candidates,
        "selected": selected,
        "weights": {**DEFAULT_WEIGHTS, **(weights or {})},
    }


def register(app: Any, bridge: Any) -> None:
    from .tools.common import fmt

    async def plan_mine_candidates_tool(
        resources: dict[str, Any] | None = None,
        terrain: dict[str, Any] | None = None,
        infra: dict[str, Any] | None = None,
        resource_name: str | None = None,
        drill_name: str = "electric-mining-drill",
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
        strategies: list[str] | None = None,
        weights: dict[str, float] | None = None,
    ) -> str:
        """Enumerate mine layout strategies, validate + score each, select the best feasible one."""
        if not resources:
            raise ToolError("resources is required (survey_resources payload)")
        if resource_points is None and isinstance(resources, dict) and isinstance(resources.get("list"), list):
            resource_points = [p for p in resources["list"] if isinstance(p, dict)]
        return fmt(generate_mine_candidates(
            resources=resources, terrain=terrain, infra=infra, resource_name=resource_name,
            drill_name=drill_name, mining_area=mining_area, belt_name=belt_name, belt_throughput=belt_throughput,
            output_rate_per_drill=output_rate_per_drill, substation_radius=substation_radius,
            pole_spacing=pole_spacing, construction_radius=construction_radius,
            inventory=inventory, resource_points=resource_points,
            coverage_target=coverage_target, facts=facts, strategies=strategies, weights=weights,
        ))
    app.tool(name="plan_mine_candidates", description="Enumerate mine layout strategies, validate and score each (P2).")(plan_mine_candidates_tool)
