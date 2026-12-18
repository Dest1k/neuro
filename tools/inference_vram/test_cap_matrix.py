import unittest

from cap_matrix import BATCH, CAPS, CONTEXT, MIB, OUTPUT, cases, plan, profile_bytes
from indexer_steps import query_slices


class CapMatrix(unittest.TestCase):
    def test_no_compressed_position(self):
        empty = plan(1, 1, 2, 512)
        self.assertEqual(empty.queries, ())
        self.assertEqual(empty.matrix_bytes, ())
        self.assertEqual(empty.adjacent_bytes, 0)
        self.assertEqual(empty.metadata_bytes, 0)
        first = plan(2, 1, 2, 512)
        self.assertEqual(first.adjacent_bytes, 4)
        self.assertEqual(first.metadata_bytes, 4)

    def test_exact_boundaries(self):
        for cap in CAPS:
            for r in (1, 2):
                at = cap * 64 * r
                self.assertEqual(plan(at, BATCH, r, cap).queries, (4096,))
                self.assertEqual(len(plan(at + r, BATCH, r, cap).queries), 2)
        self.assertEqual(plan(32704, 4032, 1, 256).queries, (2052, 1980))
        self.assertEqual(plan(32704, 4032, 2, 256).queries, (4032,))
        self.assertEqual(plan(65472, 4032, 2, 256).queries, (2050, 1982))
        self.assertEqual(plan(65472, 4032, 2, 256).adjacent_bytes,
                         plan(65472, 4032, 2, 512).matrix_bytes[0])

    def test_full_steps_and_replay(self):
        n = 0
        for cap, window, *_ in cases():
            for start in range(0, window - OUTPUT, BATCH):
                end = min(start + BATCH, window - OUTPUT)
                for r in (1, 2):
                    for m in (128, end - start):
                        p = plan(end, m, r, cap)
                        chunks = list(query_slices(end, m, cap, r))
                        self.assertEqual(p.queries, tuple(c.queries for c in chunks))
                        self.assertEqual(p.metadata_bytes, sum(c.token_to_seq_bytes for c in chunks))
                        self.assertEqual(sum(p.queries), m)
                        self.assertTrue(all(0 < x <= cap * MIB for x in p.matrix_bytes))
                        self.assertEqual(sum(p.matrix_bytes), m * (end // r) * 4)
                        self.assertLessEqual(p.adjacent_bytes, 2 * cap * MIB)
                        n += 1
        self.assertEqual(n, 8160)

    def test_metadata(self):
        ends = [(len(a.queries), len(b.queries), len(c.queries),
                 round((a.metadata_bytes + b.metadata_bytes) / MIB))
                for _, w, a, b, c in cases() if w == CONTEXT]
        self.assertEqual(ends, [(32, 16, 1, 160), (63, 32, 2, 316),
                                (126, 63, 4, 630), (252, 126, 8, 1260)])

    def test_decode_profile(self):
        self.assertEqual([[profile_bytes(r, c) // MIB for r in (1, 2)] for c in CAPS],
                         [[512, 512], [256, 256], [240, 128], [240, 120]])

    def test_bad_arguments(self):
        for args in [(32, 33, 1, 512), (65536, 4096, True, 256),
                     (1048577, 1, 2, 512), (64, 32, 2, 0), (1, 1, 3, 64)]:
            with self.assertRaises(ValueError):
                plan(*args)
