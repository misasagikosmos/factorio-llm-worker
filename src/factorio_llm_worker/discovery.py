"""P3 resource-patch discovery: chunked, budget-bounded, fog-safe.

Discovery is deterministic code, never LLM reasoning: scan the anchor
chunk, pick the target component, then scan frontier chunks until every
tile within halo of the patch has been observed (boundary closed) or
the budget runs out. Uncharted chunks are never marked observed, so an
expansion that hits the fog stops with PARTIAL_VISIBILITY instead of
pretending the patch ends there.

The bridge is duck-typed (async call(method, params)) so tests can stub
chunk scans without a game.
"""

from __future__ import annotations

from typing import Any

from . import spatial
from .bridge import ModError

DEFAULT_CHUNK_SIZE = 32
DEFAULT_HALO = 5
DEFAULT_MAX_CHUNKS = 64
DEFAULT_MAX_ROUNDS = 10


def _point_tile(point: dict[str, Any]) -> tuple[int, int] | None:
    tile = point.get("tile")
    if isinstance(tile, dict) and isinstance(tile.get("x"), int) and isinstance(tile.get("y"), int):
        return (tile["x"], tile["y"])
    pos = point.get("position")
    if isinstance(pos, dict) and isinstance(pos.get("x"), (int, float)) and isinstance(pos.get("y"), (int, float)):
        return spatial.tile_of(pos["x"], pos["y"])
    return None


def _bbox_to_center_bbox(bbox: dict[str, int] | None) -> dict[str, Any] | None:
    """Half-open tile bbox -> legacy .5-centre bbox used by plan_mine."""
    if not bbox:
        return None
    return {
        "left_top": {"x": bbox["x_min"] + 0.5, "y": bbox["y_min"] + 0.5},
        "right_bottom": {"x": bbox["x_max"] - 0.5, "y": bbox["y_max"] - 0.5},
        "width": bbox["x_max"] - bbox["x_min"],
        "height": bbox["y_max"] - bbox["y_min"],
    }


def patch_to_survey_payload(patch: dict[str, Any]) -> dict[str, Any]:
    """Convert a discovered patch into the survey_resources payload shape
    that plan_mine / plan_mine_candidates already consume."""
    resource = {
        "name": patch["resource_name"],
        "tiles": patch["tiles"],
        "total_amount": patch["total_amount"],
        "min_amount": patch.get("min_amount"),
        "max_amount": patch.get("max_amount"),
        "bbox": _bbox_to_center_bbox(patch.get("tile_bbox")),
        "tile_bbox": patch.get("tile_bbox"),
    }
    return {
        "meta": {"surface": patch.get("surface", "nauvis"), "truncated": False,
                 "discovery": patch.get("evidence")},
        "resources": [resource],
        "list": patch.get("points", []),
    }


async def _scan_chunk(bridge: Any, *, surface: str, chunk: tuple[int, int], resource_name: str | None, chunk_size: int) -> dict[str, Any]:
    try:
        data = await bridge.call("survey_resource_chunk", {
            "surface": surface, "area": spatial.chunk_area(chunk, chunk_size),
            "resource_name": resource_name, "chunk_size": chunk_size,
        })
    except ModError as exc:
        raise ValueError("chunk scan failed at " + str(chunk) + ": " + str(exc)) from exc
    if not isinstance(data, dict):
        raise ValueError("chunk scan returned unexpected payload at " + str(chunk))
    return data


async def discover_resource_patch(
    bridge: Any,
    *,
    anchor: dict[str, Any],
    resource_name: str | None = None,
    surface: str = "nauvis",
    halo: int = DEFAULT_HALO,
    connectivity: int = 8,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
    max_chunks: int = DEFAULT_MAX_CHUNKS,
    max_rounds: int = DEFAULT_MAX_ROUNDS,
) -> dict[str, Any]:
    """Discover the natural patch at anchor (a {x, y} world position).

    Returns a summary only: geometry, totals, evidence flags and the
    untruncated point list (kept for plan_mine_at internal use, never
    forwarded to the LLM by the tool wrapper). Status is COMPLETE only
    when the halo ring is fully observed; BUDGET_EXHAUSTED /
    PARTIAL_VISIBILITY mean the patch may still extend beyond the
    scanned region.
    """
    if not isinstance(anchor, dict) or not isinstance(anchor.get("x"), (int, float)) or not isinstance(anchor.get("y"), (int, float)):
        raise ValueError("anchor is required: {x, y}")
    if halo < 0 or max_chunks < 1 or max_rounds < 1:
        raise ValueError("halo must be >= 0 and budgets must be positive")
    anchor_tile = spatial.tile_of(anchor["x"], anchor["y"])
    amounts: dict[str, dict[tuple[int, int], float]] = {}
    observed_chunks: set[tuple[int, int]] = set()
    uncharted_chunks: set[tuple[int, int]] = set()
    attempted_chunks: set[tuple[int, int]] = set()
    scanned = 0

    async def scan(chunk: tuple[int, int]) -> None:
        nonlocal scanned
        if chunk in attempted_chunks or scanned >= max_chunks:
            return
        attempted_chunks.add(chunk)
        data = await _scan_chunk(bridge, surface=surface, chunk=chunk, resource_name=resource_name, chunk_size=chunk_size)
        scanned += 1
        visibility = data.get("visibility") or {}
        for c in visibility.get("observed_chunks") or []:
            observed_chunks.add((c["x"], c["y"]))
        for c in visibility.get("uncharted_chunks") or []:
            uncharted_chunks.add((c["x"], c["y"]))
        if (chunk[0], chunk[1]) not in observed_chunks:
            return
        for point in data.get("points") or []:
            tile = _point_tile(point)
            amount = point.get("amount")
            if tile is None or not isinstance(amount, (int, float)):
                continue
            amounts.setdefault(point.get("name") or resource_name or "unknown", {})[tile] = float(amount)

    await scan(spatial.chunk_of(anchor_tile[0], anchor_tile[1], chunk_size))

    def target_component() -> tuple[str, set[tuple[int, int]]] | None:
        if resource_name:
            tiles = set(amounts.get(resource_name, {}))
            if not tiles:
                return None
            comp = spatial.select_component(spatial.connected_components(tiles, connectivity), anchor_tile)
            return (resource_name, comp) if comp else None
        # No explicit resource: prefer the component under the anchor tile
        # regardless of name, then fall back to the nearest component.
        for name in sorted(amounts):
            tiles = set(amounts.get(name, {}))
            if anchor_tile in tiles:
                return name, spatial.select_component(spatial.connected_components(tiles, connectivity), anchor_tile)  # type: ignore[return-value]
        for name in sorted(amounts):
            tiles = set(amounts.get(name, {}))
            if tiles:
                comp = spatial.select_component(spatial.connected_components(tiles, connectivity), anchor_tile)
                if comp:
                    return name, comp
        return None

    picked = target_component()
    if not picked:
        return {
            "status": "NO_RESOURCE_FOUND",
            "anchor": {"x": anchor["x"], "y": anchor["y"]},
            "resource_name": resource_name,
            "evidence": {"payload_complete": True, "boundary_closed": False,
                         "component_resolved": False, "snapshot_consistent": True,
                         "visibility": "COMPLETE" if not uncharted_chunks else "PARTIAL"},
            "scanned_chunks": scanned,
            "observed_chunks": sorted(observed_chunks),
            "uncharted_chunks": sorted(uncharted_chunks),
        }
    name, patch = picked

    status = "BUDGET_EXHAUSTED"
    for _round in range(max_rounds):
        observed_tiles: set[tuple[int, int]] = set()
        for tiles in amounts.values():
            observed_tiles.update(tiles)
        for cx, cy in observed_chunks:
            for tx in range(cx * chunk_size, (cx + 1) * chunk_size):
                for ty in range(cy * chunk_size, (cy + 1) * chunk_size):
                    observed_tiles.add((tx, ty))
        frontier = spatial.frontier_tiles(patch, observed_tiles, halo=halo, connectivity=connectivity)
        if not frontier:
            status = "COMPLETE"
            break
        todo = spatial.frontier_chunks(frontier, observed_chunks, chunk_size)
        if not todo:
            status = "BUDGET_EXHAUSTED"
            break
        if scanned >= max_chunks:
            status = "BUDGET_EXHAUSTED"
            break
        before_observed = len(observed_chunks)
        before_scanned = scanned
        for chunk in todo:
            if scanned >= max_chunks:
                break
            await scan(chunk)
        if len(observed_chunks) == before_observed and scanned == before_scanned:
            # No new observation this round: every frontier chunk is already
            # attempted and uncharted (fog). Do not spin on the same chunks.
            status = "PARTIAL_VISIBILITY" if uncharted_chunks else "BUDGET_EXHAUSTED"
            break
        picked = target_component()
        if not picked:
            break
        name, patch = picked
    if status == "COMPLETE" and uncharted_chunks:
        status = "PARTIAL_VISIBILITY"

    patch_amounts = amounts.get(name, {})
    bbox = spatial.tile_bbox(patch)
    all_components = spatial.connected_components(set(patch_amounts), connectivity)
    nearby = []
    for comp in all_components:
        if comp == patch:
            continue
        dist = min(max(abs(t[0] - p[0]), abs(t[1] - p[1])) for t in comp for p in patch)
        nearby.append({"tiles": len(comp), "tile_bbox": spatial.tile_bbox(comp), "min_chebyshev_distance": dist})
    nearby.sort(key=lambda n: n["min_chebyshev_distance"])
    points = [
        {"name": name, "position": {"x": t[0] + 0.5, "y": t[1] + 0.5}, "amount": patch_amounts[t]}
        for t in sorted(patch)
    ]
    return {
        "status": status,
        "surface": surface,
        "anchor": {"x": anchor["x"], "y": anchor["y"]},
        "resource_name": name,
        "component_key": name + "@" + str(anchor_tile[0]) + "," + str(anchor_tile[1]),
        "tiles": len(patch),
        "total_amount": sum(patch_amounts[t] for t in patch),
        "min_amount": min((patch_amounts[t] for t in patch), default=None),
        "max_amount": max((patch_amounts[t] for t in patch), default=None),
        "tile_bbox": bbox,
        "build_region": spatial.expand_bbox(bbox, halo) if bbox else None,
        "halo": halo,
        "connectivity": connectivity,
        "nearby_components": nearby,
        "points": points,
        "evidence": {
            "payload_complete": True,
            "boundary_closed": status in ("COMPLETE", "PARTIAL_VISIBILITY"),
            "component_resolved": True,
            "snapshot_consistent": True,
            "visibility": "PARTIAL" if uncharted_chunks else "COMPLETE",
        },
        "scanned_chunks": scanned,
        "observed_chunks": sorted(observed_chunks),
        "uncharted_chunks": sorted(uncharted_chunks),
    }
