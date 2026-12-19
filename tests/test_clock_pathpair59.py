"""Check the frozen pair, the kernel endpoint and the nested edge interval."""

import unittest

from tools.clock_pathpair59 import DATA, read_pair, report


class PathPair59(unittest.TestCase):
    def test_both_samples(self):
        pair = report(read_pair(DATA))
        self.assertEqual(pair["overlap_ns"], 211195771)
        a, b = pair["samples"]
        self.assertEqual(
            [a["upper_margin_ns"], b["upper_margin_ns"]], [29150896, 71034755]
        )
        self.assertEqual([a["rtt_ns"], b["rtt_ns"]], [289004756, 196878208])
        for r in (a, b):
            self.assertEqual(
                sum(r["edge_parts_ns"].values())
                + r["bridge_remainder_ns"]
                + r["outside_bridge_ns"],
                r["rtt_ns"],
            )

    def test_missing_or_reversed(self):
        rows = read_pair(DATA)
        for incomplete in (rows[:1], rows[1:], rows[::-1], [rows[1], rows[1]]):
            with self.assertRaises(ValueError):
                report(incomplete)

    def test_wrong_boundary_or_order(self):
        for key, value in (
            ("t3_minus_t4_ns", 674752390 - 65419),
            ("guard_start_ticks", 0),
            ("write_begin_ticks", 0),
            ("q_to_admitted_ns", 180000000),
            ("hi_ns", 1000000001),
        ):
            with self.subTest(key=key):
                rows = read_pair(DATA)
                rows[0][key] = value
                with self.assertRaises(ValueError):
                    report(rows)

    def test_return_from_write_is_not_nested(self):
        rows = read_pair(DATA)
        old = report(rows)["samples"][0]
        rows[0]["written_ticks"] += 1
        new = report(rows)["samples"][0]
        self.assertEqual(new["bridge_remainder_ns"], old["bridge_remainder_ns"])
        self.assertEqual(new["write_call_ns"], old["write_call_ns"] + 100)
