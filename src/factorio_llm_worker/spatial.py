"""Pure spatial math for P3 discovery: tiles, chunks, components, RLE.

No game connection. All coordinates are integer tiles internally; world
positions (.5 centres) convert with floor. Bounding boxes are half-open:
(x_min, y_min, x_max_exclusive, y_max_exclusive).
"""

from __future__ import annotations

import math
from typing import Iterable

CHUNK_SIZE = 32


def tile_of(x: float, y: float) -> tuple[int, int]:
    return (math.floor(x), math.floor(y))


def chunk_of(x: float, y: float, size: int = CHUNK_SIZE) -> tuple[int, int]:
    return (math.floor(x / size), math.floor(y / size))


def tile_key(tile: tuple[int, int]) -> str:
    return f"{tile[0]},{tile[1]}"


def chunk_key(chunk: tuple[int, int]) -> str:
    return f"{chunk[0]},{chunk[1]}"


def chunk_area(chunk: tuple[int, int], size: int = CHUNK_SIZE) -> dict[str, dict[str, float]]:
    """Half-open world area of a chunk (for Lua scans)."""
    return {
        "left_top": {"x": float(chunk[0] * size), "y": float(chunk[1] * size)},
        "right_bottom": {"x": float((chunk[0] + 1) * size), "y": float((chunk[1] + 1) * size)},
    }


def chunks_overlapping(x_min: int, y_min: int, x_max_excl: int, y_max_excl: int, size: int = CHUNK_SIZE) -> list[tuple[int, int]]:
    chunks = []
    for cx in range(math.floor(x_min / size), math.floor((x_max_excl - 1) / size) + 1):
        for cy in range(math.floor(y_min / size), math.floor((y_max_excl - 1) / size) + 1):
            chunks.append((cx, cy))
    return chunks


def tile_bbox(tiles: Iterable[tuple[int, int]]) -> dict[str, int] | None:
    tiles = list(tiles)
    if not tiles:
        return None
    return {
        "x_min": min(t[0] for t in tiles),
        "y_min": min(t[1] for t in tiles),
        "x_max": max(t[0] for t in tiles) + 1,
        "y_max": max(t[1] for t in tiles) + 1,
    }


def expand_bbox(bbox: dict[str, int], halo: int) -> dict[str, int]:
    return {
        "x_min": bbox["x_min"] - halo,
        "y_min": bbox["y_min"] - halo,
        "x_max": bbox["x_max"] + halo,
        "y_max": bbox["y_max"] + halo,
    }


def neighbours(tile: tuple[int, int], connectivity: int = 8) -> list[tuple[int, int]]:
    if connectivity == 8:
        offsets = [(dx, dy) for dx in (-1, 0, 1) for dy in (-1, 0, 1) if dx or dy]
    else:  # 4-connectivity: orthogonal neighbours only, no diagonals
        offsets = [(1, 0), (-1, 0), (0, 1), (0, -1)]
    return [(tile[0] + dx, tile[1] + dy) for dx, dy in offsets]


def connected_components(tiles: set[tuple[int, int]], connectivity: int = 8) -> list[set[tuple[int, int]]]:
    """BFS components over a tile set. Deterministic: sorted seed order."""
    remaining = set(tiles)
    components: list[set[tuple[int, int]]] = []
    for seed in sorted(remaining):
        if seed not in remaining:
            continue
        comp: set[tuple[int, int]] = set()
        stack = [seed]
        remaining.discard(seed)
        while stack:
            tile = stack.pop()
            comp.add(tile)
            for n in neighbours(tile, connectivity):
                if n in remaining:
                    remaining.discard(n)
                    stack.append(n)
        components.append(comp)
    return components


def select_component(components: list[set[tuple[int, int]]], anchor: tuple[int, int]) -> set[tuple[int, int]] | None:
    """Component containing the anchor tile, else the nearest component."""
    for comp in components:
        if anchor in comp:
            return comp
    best: set[tuple[int, int]] | None = None
    best_d: float | None = None
    for comp in components:
        d = min((tile[0] - anchor[0]) ** 2 + (tile[1] - anchor[1]) ** 2 for tile in comp)
        if best_d is None or d < best_d:
            best, best_d = comp, d
    return best


def frontier_tiles(
    patch: set[tuple[int, int]],
    observed: set[tuple[int, int]],
    *,
    halo: int = 5,
    connectivity: int = 8,
) -> set[tuple[int, int]]:
    """Unobserved tiles within Chebyshev distance <= halo of the patch.

    Boundary is closed when this set is empty: every tile in the halo ring
    has been observed, so no unobserved tile can still join the patch and
    any satellite patch inside the halo has been seen (and reported).
    """
    out: set[tuple[int, int]] = set()
    for tile in patch:
        for dx in range(-halo, halo + 1):
            for dy in range(-halo, halo + 1):
                cand = (tile[0] + dx, tile[1] + dy)
                if cand not in patch and cand not in observed:
                    out.add(cand)
    return out


def frontier_chunks(frontier: set[tuple[int, int]], observed_chunks: set[tuple[int, int]], size: int = CHUNK_SIZE) -> list[tuple[int, int]]:
    wanted = {chunk_of(t[0], t[1], size) for t in frontier} - observed_chunks
    return sorted(wanted)


def encode_rle_rows(tiles: set[tuple[int, int]], origin: tuple[int, int], size: int = CHUNK_SIZE) -> list[list[int]]:
    """Rows of [y_offset, x_start, length, ...] within a chunk-sized box."""
    rows: list[list[int]] = []
    by_y: dict[int, list[int]] = {}
    for tx, ty in tiles:
        by_y.setdefault(ty, []).append(tx)
    for ty in sorted(by_y):
        xs = sorted(by_y[ty])
        row = [ty - origin[1]]
        start = prev = xs[0]
        for x in xs[1:]:
            if x == prev + 1:
                prev = x
                continue
            row.extend([start - origin[0], prev - start + 1])
            start = prev = x
        row.extend([start - origin[0], prev - start + 1])
        rows.append(row)
    return rows


def decode_rle_rows(rows: list[list[int]], origin: tuple[int, int]) -> set[tuple[int, int]]:
    tiles: set[tuple[int, int]] = set()
    for row in rows:
        y = origin[1] + row[0]
        for i in range(1, len(row), 2):
            start = origin[0] + row[i]
            for dx in range(row[i + 1]):
                tiles.add((start + dx, y))
    return tiles
