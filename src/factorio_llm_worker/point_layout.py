"""P5 point-driven drill layout: greedy set-cover over resource tiles.

The bbox-sweep strategies (P2) place drills on a rectangular grid and
waste most of them on empty tiles of a sparse patch. This generator
works from the resource points themselves: a drill is only ever placed
where its mining_area actually covers resource tiles, directions are
free (the output tile must be free and unique), and drills are added
greedily by newly covered tiles (amount tie-break, lexicographic
centre tie-break) until no placement improves coverage.

By construction every drill is effective (ineffective_drills == 0) and
no output tile lands inside a drill footprint. Coverage is whatever
the geometry allows -- the independent validator re-derives it, so a
good-looking layout is never trusted on self-report.
"""

from __future__ import annotations

import math
from typing import Any

# Local copies: importing tools.planning here would cycle via tools/__init__ -> candidates.
_DIR_VEC = {0: (0, -1), 4: (1, 0), 8: (0, 1), 12: (-1, 0)}


def _pos(x: float, y: float) -> dict[str, float]:
    return {"x": float(x), "y": float(y)}


def _tile_of_point(point: dict[str, Any]) -> tuple[int, int] | None:
    pos = point.get("position")
    if not isinstance(pos, dict):
        return None
    x, y = pos.get("x"), pos.get("y")
    if not isinstance(x, (int, float)) or not isinstance(y, (int, float)):
        return None
    return (math.floor(x), math.floor(y))


def _pos_tile(pos: Any) -> tuple[int, int] | None:
    if not isinstance(pos, dict):
        return None
    x, y = pos.get("x"), pos.get("y")
    if not isinstance(x, (int, float)) or not isinstance(y, (int, float)):
        return None
    return (math.floor(x), math.floor(y))


def _dedup_tiles(points: list[dict[str, Any]], resource_name: str | None) -> dict[tuple[int, int], float]:
    tiles: dict[tuple[int, int], float] = {}
    for point in points:
        if not isinstance(point, dict):
            continue
        if resource_name and point.get("name") and point["name"] != resource_name:
            continue
        tile = _tile_of_point(point)
        if tile is None:
            continue
        amount = point.get("amount")
        value = float(amount) if isinstance(amount, (int, float)) and not isinstance(amount, bool) else 0.0
        tiles[tile] = max(tiles.get(tile, 0.0), value)
    return tiles


def _block(centre: tuple[int, int], n: int) -> set[tuple[int, int]]:
    sx, sy = centre[0] - n // 2, centre[1] - n // 2
    return {(sx + dx, sy + dy) for dx in range(n) for dy in range(n)}


def _inside_half_open(tile: tuple[int, int], bbox: dict[str, int]) -> bool:
    return bbox["x_min"] <= tile[0] < bbox["x_max"] and bbox["y_min"] <= tile[1] < bbox["y_max"]


def _greedy_layout(
    tiles: dict[tuple[int, int], float],
    candidates: list[tuple[tuple[int, int], set[tuple[int, int]], int, tuple[int, int]]],
    *,
    footprint: int,
    mining_area: int,
    step: int,
    outward: dict[tuple[int, int], int],
    variant: int,
    min_sep: int = 0,
) -> tuple[list[dict[str, Any]], list[dict[str, float]]]:
    """One greedy pass. Variant only changes tie-breaking, never legality:
    footprint overlap, output-tile reuse and footprint-over-output are
    all forbidden in every variant."""
    drills: list[dict[str, Any]] = []
    outputs: list[dict[str, float]] = []
    covered_all: set[tuple[int, int]] = set()
    used_footprints: set[tuple[int, int]] = set()
    used_outputs: set[tuple[int, int]] = set()
    placed_centres: list[tuple[int, int]] = []
    while True:
        best: tuple[tuple, tuple, tuple[int, int], set[tuple[int, int]], int, tuple[int, int]] | None = None
        for centre, covered, direction, output in candidates:
            if _block(centre, footprint) & used_footprints:
                continue
            # Alley rule: keep at least (min_sep - footprint) free tiles
            # between footprints so belts/poles have a corridor. When the
            # mining area reaches past the footprint (5x5 vs 3x3), a
            # min_sep of footprint+2 leaves mining areas exactly abutting,
            # so coverage is not lost by leaving the gap.
            if min_sep and any(max(abs(centre[0] - pc[0]), abs(centre[1] - pc[1])) < min_sep for pc in placed_centres):
                continue
            if output in used_outputs or output in used_footprints:
                continue
            if _block(centre, footprint) & used_outputs:
                continue
            # Do not seal an existing output tile: every output tile must keep
            # at least one neighbour tile free of footprints (besides the
            # neighbour back toward its own drill), or no belt can leave it.
            new_block = _block(centre, footprint)
            for out_tile in used_outputs:
                exits = [(out_tile[0] + dx, out_tile[1] + dy) for dx, dy in _DIR_VEC.values()]
                if not any(e not in used_footprints and e not in used_outputs and e not in new_block for e in exits):
                    break
            else:
                pass
            if any(
                not any(e not in used_footprints and e not in used_outputs and e not in new_block for e in
                        [(out_tile[0] + dx, out_tile[1] + dy) for dx, dy in _DIR_VEC.values()])
                for out_tile in used_outputs):
                continue

            new = covered - covered_all
            if not new:
                continue
            primary = (sum(tiles[t] for t in new), len(new)) if variant in (4, 5) else (len(new), sum(tiles[t] for t in new))
            if variant in (1, 5):  # prefer centres sitting on a resource tile
                tie = (0 if centre in tiles else 1, centre, direction)
            elif variant == 6:  # prefer output tiles on empty (non-resource) tiles
                tie = (0 if output not in tiles else 1, centre, direction)
            elif variant == 2:  # reverse lexicographic centre order
                tie = (tuple(-v for v in centre), direction)
            elif variant == 3:  # face inward (opposite of outward)
                tie = (0 if direction != outward[centre] else 1, centre, direction)
            else:  # variant 0: face outward, lexicographic centre order
                tie = (0 if direction == outward[centre] else 1, centre, direction)
            # primary: larger is better; tie: smaller is better.
            if best is None or primary > best[0] or (primary == best[0] and tie < best[1]):
                best = (primary, tie, centre, covered, direction, output)
        if best is None:
            break
        _, _, centre, covered, direction, output = best
        drills.append({"position": _pos(centre[0] + 0.5, centre[1] + 0.5), "direction": direction})
        outputs.append(_pos(output[0] + 0.5, output[1] + 0.5))
        covered_all |= covered
        used_footprints |= _block(centre, footprint)
        used_outputs.add(output)
        placed_centres.append(centre)
    return drills, outputs


def generate_point_layout(
    resource_points: list[dict[str, Any]] | None,
    *,
    footprint: int,
    mining_area: int,
    resource_name: str | None = None,
    build_region: dict[str, int] | None = None,
) -> dict[str, Any]:
    """Greedy point-driven layout. Returns drills, output tiles, coverage.

    Runs four tie-breaking variants and keeps the best (most covered
    tiles, fewest drills). Empty/None points -> empty layout (validator
    reports UNKNOWN). Raises ValueError on non-positive footprint/mining_area.
    """
    if not isinstance(footprint, int) or isinstance(footprint, bool) or footprint < 1:
        raise ValueError("footprint must be a positive integer (tiles)")
    if not isinstance(mining_area, int) or isinstance(mining_area, bool) or mining_area < 1:
        raise ValueError("mining_area must be a positive integer (tiles)")
    if not resource_points:
        return {"drills": [], "output_tiles": [], "covered_tiles": 0, "total_tiles": 0}
    tiles = _dedup_tiles(resource_points, resource_name)
    if not tiles:
        return {"drills": [], "output_tiles": [], "covered_tiles": 0, "total_tiles": 0}
    # Alley separation: only meaningful when mining area extends beyond the
    # footprint (e.g. 5x5 mining on a 3x3 footprint). Then centres at
    # footprint+2 leave a 2-tile corridor between footprints while the
    # mining areas still abut, so belts/poles fit without coverage loss.
    # When mining_area <= footprint, an alley tile would be dead ground,
    # so no separation is imposed.
    min_sep = footprint + 2 if mining_area >= footprint + 2 else 0
    xs = [t[0] for t in tiles]
    ys = [t[1] for t in tiles]
    mid_x, mid_y = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
    long_x = (max(xs) - min(xs)) >= (max(ys) - min(ys))
    step = footprint // 2 + 1
    candidates: list[tuple[tuple[int, int], set[tuple[int, int]], int, tuple[int, int]]] = []
    outward: dict[tuple[int, int], int] = {}
    for cx in range(min(xs) - mining_area, max(xs) + mining_area + 1):
        for cy in range(min(ys) - mining_area, max(ys) + mining_area + 1):
            centre = (cx, cy)
            if build_region and not all(_inside_half_open(t, build_region) for t in _block(centre, footprint)):
                continue
            covered = _block(centre, mining_area) & set(tiles)
            if not covered:
                continue  # never place a drill whose mining area has no resource
            outward[centre] = (0 if cy <= mid_y else 8) if long_x else (4 if cx <= mid_x else 12)
            for direction, (dx, dy) in _DIR_VEC.items():
                candidates.append((centre, covered, direction, (cx + dx * step, cy + dy * step)))
    best_drills: list[dict[str, Any]] = []
    best_outputs: list[dict[str, float]] = []
    best_covered = -1
    best_score: tuple[int, float, int] | None = None
    for variant in range(7):
        drills, outputs = _greedy_layout(
            tiles, candidates, footprint=footprint, mining_area=mining_area,
            step=step, outward=outward, variant=variant, min_sep=min_sep)
        covered_all: set[tuple[int, int]] = set()
        for d in drills:
            centre = _pos_tile(d["position"]) or (0, 0)
            covered_all |= _block(centre, mining_area) & set(tiles)
        # Prefer layouts that satisfy both coverage definitions: score by
        # the weaker of spatial / amount-weighted coverage, then counts.
        total_amount = sum(tiles.values())
        weighted = (sum(tiles[t] for t in covered_all) / total_amount) if total_amount > 0 else 0.0
        score = (min(len(covered_all) / len(tiles), weighted), len(covered_all), -len(drills))
        if best_score is None or score > best_score:
            best_drills, best_outputs, best_covered, best_score = drills, outputs, len(covered_all), score
    # Local swap pass on the winning layout: a centre covering an uncovered
    # tile that conflicts with exactly one placed drill is swapped in when
    # total covered tiles strictly increase.
    drills, outputs = best_drills, best_outputs
    for _ in range(20):
        covered_now: set[tuple[int, int]] = set()
        for d in drills:
            c = _pos_tile(d["position"]) or (0, 0)
            covered_now |= _block(c, mining_area) & set(tiles)
        uncovered = set(tiles) - covered_now
        if not uncovered:
            break
        best_swap: tuple[int, int, dict[str, Any], dict[str, float]] | None = None
        for tile in sorted(uncovered):
            for cx in range(tile[0] - mining_area, tile[0] + mining_area + 1):
                for cy in range(tile[1] - mining_area, tile[1] + mining_area + 1):
                    centre = (cx, cy)
                    if tile not in _block(centre, mining_area):
                        continue
                    if build_region and not all(_inside_half_open(t, build_region) for t in _block(centre, footprint)):
                        continue
                    for direction, (dx, dy) in _DIR_VEC.items():
                        output = (cx + dx * step, cy + dy * step)
                        conflicts: set[int] = set()
                        for idx, d in enumerate(drills):
                            dc = _pos_tile(d["position"]) or (0, 0)
                            if _block(centre, footprint) & _block(dc, footprint):
                                conflicts.add(idx)
                            if output == _pos_tile(outputs[idx]):
                                conflicts.add(idx)
                            if _pos_tile(outputs[idx]) in _block(centre, footprint):
                                conflicts.add(idx)
                            if output in _block(dc, footprint):
                                conflicts.add(idx)
                        if len(conflicts) != 1:
                            continue
                        # Alley rule must survive swaps too: the replacement
                        # centre must keep min_sep from every other drill.
                        if min_sep and any(
                            idx2 != idx and max(abs(centre[0] - _pos_tile(drills[idx2]["position"])[0]),
                                                abs(centre[1] - _pos_tile(drills[idx2]["position"])[1])) < min_sep
                            for idx2 in range(len(drills))):
                            continue
                        idx = next(iter(conflicts))
                        dc = _pos_tile(drills[idx]["position"]) or (0, 0)
                        remaining = covered_now - (_block(dc, mining_area) & set(tiles))
                        net = len((_block(centre, mining_area) & set(tiles)) - remaining) - len(covered_now - remaining)
                        if net > 0 and (best_swap is None or net > best_swap[0]):
                            best_swap = (net, idx, {"position": _pos(cx + 0.5, cy + 0.5), "direction": direction},
                                         _pos(output[0] + 0.5, output[1] + 0.5))
        if best_swap is None:
            break
        _, idx, new_drill, new_out = best_swap
        del drills[idx]
        del outputs[idx]
        drills.append(new_drill)
        outputs.append(new_out)
    covered_all = set()
    for d in drills:
        centre = _pos_tile(d["position"]) or (0, 0)
        covered_all |= _block(centre, mining_area) & set(tiles)
    return {
        "drills": drills,
        "output_tiles": outputs,
        "covered_tiles": len(covered_all),
        "total_tiles": len(tiles),
    }
