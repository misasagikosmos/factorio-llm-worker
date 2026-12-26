"""Independent plan validator (P0).

Pure functions, deliberately NOT importing planning: the validator must
re-derive quality metrics from the raw inputs (resource points + drill
placements), never trust the generator's self-report. See docs/05-planner-knowledge.md.

Coverage definitions (tile model):
  - A resource point occupies tile (floor(x), floor(y)).
  - A drill with an n x n footprint centred on its position covers the n x n
    block of tiles centred on (floor(x), floor(y)) -- start = centre - n//2.
  - Spatial coverage   = |covered distinct resource tiles| / |distinct resource tiles|
  - Weighted coverage  = sum(amount on covered tiles) / sum(amount on all tiles)
    (only when every distinct tile has a numeric amount).
Duplicates of the same tile are de-duplicated (max amount kept) so a
re-surveyed or double-listed tile is never double-counted.
When the point list is missing, empty, or truncated, coverage is UNKNOWN --
never computed from a partial denominator.
"""

from __future__ import annotations

import math
from typing import Any


def _is_num(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _tile_of(pos: Any) -> tuple[int, int] | None:
    if isinstance(pos, dict):
        x, y = pos.get("x"), pos.get("y")
    elif isinstance(pos, (list, tuple)) and len(pos) == 2:
        x, y = pos[0], pos[1]
    else:
        return None
    if not _is_num(x) or not _is_num(y):
        return None
    return (math.floor(float(x)), math.floor(float(y)))


def _covered_tiles(drills: Any, footprint: int) -> set[tuple[int, int]]:
    covered: set[tuple[int, int]] = set()
    if not isinstance(drills, (list, tuple)):
        return covered
    for drill in drills:
        if not isinstance(drill, dict):
            continue
        tile = _tile_of(drill.get("position"))
        if tile is None:
            continue
        start_x = tile[0] - footprint // 2
        start_y = tile[1] - footprint // 2
        for dx in range(footprint):
            for dy in range(footprint):
                covered.add((start_x + dx, start_y + dy))
    return covered


def _result(rule_id: str, status: str, actual: float | None, required: float, evidence: dict[str, Any]) -> dict[str, Any]:
    return {
        "rule_id": rule_id,
        "phase": "performance",
        "status": status,
        "actual": actual,
        "required": required,
        "evidence": evidence,
    }


def _unknown(rule_id: str, required: float, evidence: dict[str, Any]) -> dict[str, Any]:
    return _result(rule_id, "UNKNOWN", None, required, evidence)


def evaluate_coverage(
    *,
    resource_points: list[dict[str, Any]] | None,
    drills: list[dict[str, Any]],
    footprint: int,
    mining_area: int | None = None,
    resource_name: str | None = None,
    coverage_target: float = 0.8,
    truncated: bool = False,
) -> list[dict[str, Any]]:
    """Evaluate spatial + amount-weighted coverage of drills over resource points.

    Returns two CheckResult dicts: resource.coverage and resource.weighted_coverage.
    Status is PASS/FAIL against coverage_target, or UNKNOWN when evidence is
    missing/partial. Raises ValueError on invalid footprint / target.

    Coverage is measured over the drill's mining area, a separate concept
    from its placement footprint (collision). When mining_area is not
    supplied it defaults to footprint; callers with a probed mining_area
    must pass it explicitly.
    """
    if not isinstance(footprint, int) or isinstance(footprint, bool) or footprint < 1:
        raise ValueError("footprint must be a positive integer (tiles)")
    if mining_area is None:
        mining_area = footprint
    if not isinstance(mining_area, int) or isinstance(mining_area, bool) or mining_area < 1:
        raise ValueError("mining_area must be a positive integer (tiles)")
    if not _is_num(coverage_target) or not 0.0 <= float(coverage_target) <= 1.0:
        raise ValueError("coverage_target must be a number in [0, 1]")
    target = float(coverage_target)
    base_evidence: dict[str, Any] = {
        "resource_name": resource_name,
        "footprint": footprint,
        "mining_area": mining_area,
        "drill_count": len(drills) if isinstance(drills, (list, tuple)) else 0,
        "truncated": bool(truncated),
    }
    if truncated:
        ev = {**base_evidence, "reason": "resource point list was truncated; partial denominator is not used"}
        return [_unknown("resource.coverage", target, dict(ev)), _unknown("resource.weighted_coverage", target, dict(ev))]
    if not isinstance(resource_points, (list, tuple)) or not resource_points:
        ev = {**base_evidence, "reason": "no per-point resource data supplied (survey_resources 'list' required)"}
        return [_unknown("resource.coverage", target, dict(ev)), _unknown("resource.weighted_coverage", target, dict(ev))]

    # De-duplicate by tile, keeping the max numeric amount seen for that tile.
    tiles: dict[tuple[int, int], float | None] = {}
    for point in resource_points:
        if not isinstance(point, dict):
            continue
        if resource_name and point.get("name") and point["name"] != resource_name:
            continue
        tile = _tile_of(point.get("position"))
        if tile is None:
            continue
        amount = point.get("amount")
        amount = float(amount) if _is_num(amount) else None
        if tile not in tiles or (amount is not None and (tiles[tile] is None or amount > tiles[tile])):
            tiles[tile] = amount
    if not tiles:
        ev = {**base_evidence, "reason": "no usable resource points for the selected resource"}
        return [_unknown("resource.coverage", target, dict(ev)), _unknown("resource.weighted_coverage", target, dict(ev))]

    covered = _covered_tiles(drills, mining_area)
    covered_tiles = [t for t in tiles if t in covered]
    spatial = len(covered_tiles) / len(tiles)
    evidence = {
        **base_evidence,
        "total_tiles": len(tiles),
        "covered_tiles": len(covered_tiles),
        "uncovered_tiles": len(tiles) - len(covered_tiles),
    }
    spatial_result = _result(
        "resource.coverage",
        "PASS" if spatial >= target else "FAIL",
        spatial,
        target,
        dict(evidence),
    )
    if any(amount is None for amount in tiles.values()):
        weighted = _unknown("resource.weighted_coverage", target, {**evidence, "reason": "some resource points have no numeric amount"})
    else:
        total_amount = sum(amount for amount in tiles.values() if amount is not None)
        covered_amount = sum(tiles[t] for t in covered_tiles if tiles[t] is not None)
        if total_amount <= 0:
            weighted = _unknown("resource.weighted_coverage", target, {**evidence, "reason": "total resource amount is not positive"})
        else:
            value = covered_amount / total_amount
            weighted = _result(
                "resource.weighted_coverage",
                "PASS" if value >= target else "FAIL",
                value,
                target,
                {**evidence, "covered_amount": covered_amount, "total_amount": total_amount},
            )
    return [spatial_result, weighted]


def count_ineffective_drills(
    resource_points: list[dict[str, Any]] | None,
    drills: list[dict[str, Any]],
    mining_area: int,
    *,
    resource_name: str | None = None,
) -> int | None:
    """Count drills whose mining area contains no target resource tile.

    Returns None when evidence is missing (no usable points) so callers
    report UNKNOWN instead of a spurious zero. A drill is effective iff
    mining_area intersect target tiles is non-empty; footprint overlap
    alone does not count.
    """
    if not isinstance(mining_area, int) or isinstance(mining_area, bool) or mining_area < 1:
        raise ValueError("mining_area must be a positive integer (tiles)")
    if not isinstance(resource_points, (list, tuple)) or not resource_points:
        return None
    tiles: set[tuple[int, int]] = set()
    for point in resource_points:
        if not isinstance(point, dict):
            continue
        if resource_name and point.get("name") and point["name"] != resource_name:
            continue
        tile = _tile_of(point.get("position"))
        if tile is not None:
            tiles.add(tile)
    if not tiles or not isinstance(drills, (list, tuple)):
        return None
    ineffective = 0
    for drill in drills:
        if not isinstance(drill, dict):
            continue
        centre = _tile_of(drill.get("position"))
        if centre is None:
            ineffective += 1
            continue
        start_x, start_y = centre[0] - mining_area // 2, centre[1] - mining_area // 2
        if not any((start_x + dx, start_y + dy) in tiles for dx in range(mining_area) for dy in range(mining_area)):
            ineffective += 1
    return ineffective
