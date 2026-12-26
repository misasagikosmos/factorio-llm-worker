"""Pure spatial math tests (P3 discovery primitives)."""

from factorio_llm_worker import spatial


def test_tile_and_chunk_of_negative_coordinates():
    assert spatial.tile_of(-0.5, -1.5) == (-1, -2)
    assert spatial.tile_of(532.5, -85.5) == (532, -86)
    assert spatial.chunk_of(-1, -1) == (-1, -1)
    assert spatial.chunk_of(31, 31) == (0, 0)
    assert spatial.chunk_of(32, 32) == (1, 1)
    assert spatial.chunk_of(-32, -32) == (-1, -1)
    assert spatial.chunk_of(-33, 0) == (-2, 0)


def test_tile_bbox_is_half_open():
    assert spatial.tile_bbox({(509, -107), (553, -65)}) == {
        "x_min": 509, "y_min": -107, "x_max": 554, "y_max": -64}
    assert spatial.tile_bbox(set()) is None
    assert spatial.expand_bbox({"x_min": 0, "y_min": 0, "x_max": 2, "y_max": 2}, 5) == {
        "x_min": -5, "y_min": -5, "x_max": 7, "y_max": 7}


def test_chunk_area_and_overlap():
    assert spatial.chunk_area((1, -1)) == {
        "left_top": {"x": 32.0, "y": -32.0}, "right_bottom": {"x": 64.0, "y": 0.0}}
    chunks = spatial.chunks_overlapping(0, 0, 32, 32)
    assert chunks == [(0, 0)]
    assert spatial.chunks_overlapping(31, 31, 33, 33) == [(0, 0), (0, 1), (1, 0), (1, 1)]


def test_connected_components_diagonal_8_vs_4():
    tiles = {(0, 0), (1, 1), (3, 3)}
    assert len(spatial.connected_components(tiles, connectivity=8)) == 2
    assert len(spatial.connected_components(tiles, connectivity=4)) == 3
    # One-tile gap separates even under 8-connectivity.
    assert len(spatial.connected_components({(0, 0), (2, 0)}, connectivity=8)) == 2


def test_select_component_anchor_then_nearest():
    comps = spatial.connected_components({(0, 0), (10, 10), (11, 10)}, connectivity=8)
    assert spatial.select_component(comps, (10, 10)) == {(10, 10), (11, 10)}
    assert spatial.select_component(comps, (9, 9)) == {(10, 10), (11, 10)}


def test_frontier_tiles_halo_ring():
    patch = {(0, 0)}
    observed = {(0, 0), (1, 0), (-1, 0), (0, 1), (0, -1)}
    frontier = spatial.frontier_tiles(patch, observed, halo=1)
    assert frontier == {(1, 1), (1, -1), (-1, 1), (-1, -1)}
    assert spatial.frontier_tiles(patch, set(patch) | {(x, y) for x in (-1, 0, 1) for y in (-1, 0, 1)}, halo=1) == set()


def test_frontier_chunks_excludes_observed():
    frontier = {(31, 0), (32, 0), (-1, 0)}
    assert spatial.frontier_chunks(frontier, {(0, 0)}) == [(-1, 0), (1, 0)]


def test_rle_round_trip():
    tiles = {(0, 0), (1, 0), (3, 0), (0, 2), (5, 2), (6, 2), (-1, -1)}
    rows = spatial.encode_rle_rows(tiles, origin=(-1, -1))
    assert spatial.decode_rle_rows(rows, origin=(-1, -1)) == tiles
    assert spatial.decode_rle_rows([], origin=(0, 0)) == set()
