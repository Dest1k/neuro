# SPDX-License-Identifier: MIT
import unittest

from flow428 import fragmentation
from kernels359 import summarize


CLOCK = "clock-428"
WINDOW = (0, 60)


def _group(intervals, lower_ns=None):
    if intervals is None:
        return None
    if lower_ns is None:
        lower_ns = sum(end - start for start, end in intervals)
    return {"intervals_ns": intervals, "lower_ns": lower_ns}


def _summary(by_rank, all_four):
    return {"by_rank": by_rank, "all_four": all_four, "unknown": {}}


def _card(index, interval):
    decode_context = f"decode-{index}"
    kraken_context = f"kraken-{index}"
    events = []
    if interval is not None:
        start, end = interval
        events = [
            ("decode", decode_context, start, end),
            ("kraken", kraken_context, start, end),
        ]
    return {
        "uuid": "GPU-00000000-0000-0000-0000-{:012d}".format(index),
        "clock_id": CLOCK,
        "error_ns": 0,
        "lost": 0,
        "coverage_ns": WINDOW,
        "decode_context": decode_context,
        "kraken_context": kraken_context,
        "events": events,
    }


class TestFragmentation(unittest.TestCase):
    def test_adjacent_segments_gaps_none_and_empty(self):
        summary = _summary(
            {
                "0": _group([(10, 20), (20, 30), (50, 60)], 30),
                "1": _group([(0, 100)], 100),
                "2": _group([], 0),
                "3": None,
            },
            None,
        )

        result = fragmentation(summary, decode_ns=(0, 100))

        self.assertEqual(result["by_rank"]["0"], {
            "segments": 2,
            "max_len_ns": 20,
            "max_gap_ns": 40,
            "total_ns": 30,
        })
        self.assertEqual(result["by_rank"]["1"], {
            "segments": 1,
            "max_len_ns": 100,
            "max_gap_ns": 0,
            "total_ns": 100,
        })
        self.assertEqual(result["by_rank"]["2"], {
            "segments": 0,
            "max_len_ns": 0,
            "max_gap_ns": 100,
            "total_ns": 0,
        })
        self.assertIsNone(result["by_rank"]["3"])
        self.assertIsNone(result["all_four"])
        summary["all_four"] = _group([(30, 40)], 10)
        with self.assertRaises(ValueError):
            fragmentation(summary, decode_ns=(0, 100))

    def test_rejects_bad_intervals_and_lower_ns(self):
        cases = (
            ("reverse", _group([(10, 5)], 5)),
            ("zero_width", _group([(10, 10)], 0)),
            ("overlap", _group([(0, 10), (9, 20)], 21)),
            ("unordered", _group([(10, 20), (5, 8)], 13)),
            ("outside", _group([(90, 110)], 20)),
            ("bad_lower", _group([(0, 10)], 9)),
        )
        for name, group in cases:
            with self.subTest(name=name):
                summary = _summary(
                    {"0": group, "1": None, "2": None, "3": None},
                    None,
                )
                with self.assertRaises(ValueError):
                    fragmentation(summary, decode_ns=(0, 100))

    def test_rejects_invalid_decode_ns(self):
        summary = _summary(
            {rank: _group([], 0) for rank in ("0", "1", "2", "3")},
            _group([], 0),
        )
        for window in ((10, 10), (20, 10), (-1, 10), (True, 10), (0, 1, 2)):
            with self.subTest(window=window):
                with self.assertRaises(ValueError):
                    fragmentation(summary, decode_ns=window)

    def test_summarize_four_positive_intervals_without_common_part(self):
        intervals = [(10, 20), (20, 30), (30, 40), (40, 50)]
        cards = {str(index): _card(index + 1, intervals[index])
                 for index in range(4)}
        summary = summarize(
            cards,
            decode_ns=WINDOW,
            decode_error_ns=0,
            clock_id=CLOCK,
        )

        for rank in ("0", "1", "2", "3"):
            self.assertIsNotNone(summary["by_rank"][rank])
            self.assertEqual(summary["by_rank"][rank]["lower_ns"], 10)
        self.assertIsNotNone(summary["all_four"])
        self.assertEqual(summary["all_four"]["lower_ns"], 0)

        result = fragmentation(summary, decode_ns=WINDOW)
        gaps = {"0": 40, "1": 30, "2": 30, "3": 40}
        for rank, gap in gaps.items():
            self.assertEqual(result["by_rank"][rank], {
                "segments": 1,
                "max_len_ns": 10,
                "max_gap_ns": gap,
                "total_ns": 10,
            })
        self.assertEqual(result["all_four"], {
            "segments": 0,
            "max_len_ns": 0,
            "max_gap_ns": 60,
            "total_ns": 0,
        })

    def test_summarize_incomplete_preserves_none(self):
        cards = {str(index): _card(index + 1, (10, 20))
                 for index in range(3)}
        summary = summarize(
            cards,
            decode_ns=WINDOW,
            decode_error_ns=0,
            clock_id=CLOCK,
        )

        self.assertIsNone(summary["by_rank"]["3"])
        self.assertIsNone(summary["all_four"])
        result = fragmentation(summary, decode_ns=WINDOW)

        self.assertIsNone(result["by_rank"]["3"])
        self.assertIsNone(result["all_four"])
        self.assertEqual(result["by_rank"]["0"], {
            "segments": 1,
            "max_len_ns": 10,
            "max_gap_ns": 40,
            "total_ns": 10,
        })

    def test_summarize_explicit_empty_trace_is_not_none(self):
        cards = {str(index): _card(index + 1, None)
                 for index in range(4)}
        summary = summarize(
            cards,
            decode_ns=WINDOW,
            decode_error_ns=0,
            clock_id=CLOCK,
        )

        for rank in ("0", "1", "2", "3"):
            self.assertIsNotNone(summary["by_rank"][rank])
            self.assertEqual(summary["by_rank"][rank]["lower_ns"], 0)
        self.assertIsNotNone(summary["all_four"])
        self.assertEqual(summary["all_four"]["lower_ns"], 0)

        result = fragmentation(summary, decode_ns=WINDOW)
        expected = {
            "segments": 0,
            "max_len_ns": 0,
            "max_gap_ns": 60,
            "total_ns": 0,
        }
        for rank in ("0", "1", "2", "3"):
            self.assertEqual(result["by_rank"][rank], expected)
        self.assertEqual(result["all_four"], expected)


if __name__ == "__main__":
    unittest.main()
