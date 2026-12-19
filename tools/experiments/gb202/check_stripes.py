#!/usr/bin/env python3
"""Scalar coverage and output-index check for GB202 S2/S3 and compact S4."""
import sys

ROWS = COLS = 128
HASH_ROWS, HASH_COLS = 8, 16
CAPACITY = 188 * 3
SHAPES = (
    (1536, 5120, 480),
    (1536, 5888, 552),
    (1536, 6016, 564),
    (1536, 6144, 576),
    (3072, 6016, 1128),
)
EXPECTED = {480: (1, 480), 552: (1, 552), 564: (1, 564),
            576: (2, 12), 1128: (2, 564)}


def ctas_2d(rows, cols, stripe=2):
    """Consecutive CTAs share one Bt column and visit distinct rows."""
    if stripe not in (2, 4) or rows % (stripe * ROWS) or cols % COLS:
        raise AssertionError("incompatible 2-D stripe or shape")
    for y in range(rows // (stripe * ROWS)):
        for x in range(cols // COLS * stripe):
            yield (y * stripe + x % stripe) * ROWS, (x // stripe) * COLS


def ctas_3d(rows, cols):
    """The proposed 3-D source: x triples A halves for one Bt column."""
    if rows % 384 or cols % COLS:
        raise AssertionError("S3 shape requires M % 384 == 0 and N % 128 == 0")
    for z in range(rows // 384):
        for y in range(cols // COLS):
            for x in range(3):
                yield (z * 3 + x) * ROWS, y * COLS


def output_tiles(positions, rows, cols):
    """Expand every CTA's four warps and 32 lanes to 8x16 output tiles."""
    tile_cols = cols // HASH_COLS
    out = {}
    for cta_m, cta_n in positions:
        for warp in range(4):
            warp_m = (warp // (COLS // 64)) * 64
            warp_n = (warp % (COLS // 64)) * 64
            for lane in range(32):
                row0 = cta_m + warp_m + (lane >> 2) * HASH_ROWS
                col0 = cta_n + warp_n + (lane & 3) * HASH_COLS
                index = (row0 // HASH_ROWS) * tile_cols + col0 // HASH_COLS
                if index in out:
                    raise AssertionError("duplicate output tile")
                out[index] = (row0, col0)
    return out


def oracle(rows, cols):
    """Independent tile oracle: every 8x16 tile and its transcript index."""
    tile_cols = cols // HASH_COLS
    return {(row // HASH_ROWS) * tile_cols + col // HASH_COLS: (row, col)
            for row in range(0, rows, HASH_ROWS)
            for col in range(0, cols, HASH_COLS)}


def main():
    for rows, cols, count in SHAPES:
        source_2d = list(ctas_2d(rows, cols))
        source_3d = list(ctas_3d(rows, cols))
        expected_ctas = {(m, n) for m in range(0, rows, ROWS)
                         for n in range(0, cols, COLS)}
        assert len(source_2d) == len(source_3d) == count
        assert set(source_2d) == set(source_3d) == expected_ctas
        tiles_2d = output_tiles(source_2d, rows, cols)
        tiles_3d = output_tiles(source_3d, rows, cols)
        expected_tiles = oracle(rows, cols)
        assert tiles_2d == tiles_3d == expected_tiles
        if (rows, cols) in ((1536, 5120), (1536, 6016)):
            source_4 = list(ctas_2d(rows, cols, 4))
            assert len(source_4) == count and set(source_4) == expected_ctas
            assert output_tiles(source_4, rows, cols) == expected_tiles
            for index in range(0, count, 4):
                group = source_4[index:index + 4]
                assert len({col for _, col in group}) == 1
                assert len({row for row, _ in group}) == 4
            print(f"{rows}x{cols}: S4 grid=({cols // COLS * 4},{rows // 512}) "
                  f"CTAs={count} tiles={len(expected_tiles)} ok")
        assert len(expected_tiles) == (rows // HASH_ROWS) * (cols // HASH_COLS)
        waves = (count + CAPACITY - 1) // CAPACITY
        tail = count - (waves - 1) * CAPACITY
        assert (waves, tail) == EXPECTED[count]
        print(f"{rows}x{cols}: CTAs={count} "
              f"S2 grid=({cols // COLS * 2},{rows // 256}) "
              f"S3 grid=(3,{cols // COLS},{rows // 384}) "
              f"waves={waves} tail={tail} tiles={len(tiles_3d)} ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
