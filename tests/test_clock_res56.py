"""Recompute both preflight bounds and the recorded abort/return timeline."""

import json
import unittest
from pathlib import Path

DOCS = Path(__file__).resolve().parents[1] / "docs"
DATA = json.loads((DOCS / "gb202-clockres56-20261220.json").read_text(encoding="utf-8"))
NS = 10**9


class Reserve56(unittest.TestCase):
    def test_second_refused_before_any_controller_change(self):
        first, second = DATA["probes"]
        for n, row in enumerate((first, second)):
            with self.subTest(sample=n + 1):
                self.assertLess(0, row["ready_ns"])
                self.assertLessEqual(row["ready_ns"], row["prep_ns"])
                self.assertLess(row["prep_ns"], 740_000_000)
                # The deployed audit saved the combined reserve, not its raw fields.
                e = row["reserve_ns"]
                self.assertEqual(e, 7_776_001)
                root = (e - 3_000_000) * 131072 // NS
                self.assertEqual((root * NS + 131071) // 131072 + 3_000_000, e)
                v, b = row["rtt_ns"], row["posted_ns"]
                self.assertTrue(0 < b < v <= row["sample_ns"] < 1_300_000_000)
                self.assertLess(row["age_ns"], 1_250_000_000)
                self.assertLess(abs(row["sample_ns"] - row["age_ns"]), 3_000_000)
                x = row["hi_ns"] - e - 1
                y = x + row["server_span_ns"]
                self.assertEqual(y - v - e, row["lo_ns"])
                self.assertEqual((x + y - b - v) // 2 - e, row["center_low_ns"])
                self.assertEqual((x + y + 3 - v) // 2 + e, row["center_high_ns"])
                self.assertEqual(
                    (row["hi_ns"] - row["lo_ns"] + 1) // 2, row["uncertainty_ns"]
                )
                self.assertEqual(row["accepted"], not n)
                self.assertEqual(row["valid"], not n)
                self.assertEqual(
                    {k for k, ok in row["checks"].items() if not ok},
                    {"rtt", "upper_ok"} if n else set(),
                )
                self.assertIsNone(row["overlap_ok"])
        self.assertEqual((first["rtt_ns"], first["hi_ns"]), (328982462, 954277973))
        self.assertEqual(second["rtt_ns"] - 460_000_000, 76_503_648)
        self.assertEqual(second["hi_ns"] - NS, 239_507_738)
        self.assertGreater(first["hi_ns"] - second["lo_ns"], 0)
        self.assertFalse(DATA["timesync_stop_intent"])

    def test_access_and_verified_return(self):
        checks = DATA["socket_checks"]
        self.assertEqual(len(checks["switch"]), 4)
        for series in (checks["before"], *checks["switch"]):
            self.assertEqual([x[0] for x in series[-2:]], ["paired", "paired"])
            self.assertLess(series[-1][1], 250_000_000)
        self.assertEqual(DATA["idle_samples"], 2)
        self.assertTrue(DATA["idle"]["complete"])
        self.assertFalse(any(v for k, v in DATA["idle"].items() if k != "complete"))
        times = DATA["offsets_ns"]
        marks = [
            times[k]
            for k in (
                "applied",
                "drained",
                "opened",
                "health",
                "request",
                "first_check",
                "confirmed",
            )
        ]
        self.assertEqual(marks, sorted(set(marks)))
        self.assertTrue(0 < marks[0] < marks[-1] < 300 * NS)
        self.assertEqual((times["opened"], marks[-1]), (4574466903, 55451465645))
        state = DATA["return"]
        self.assertEqual(state["auth"], [200, 200, 401])
        self.assertEqual((state["tp_count"], state["miner_cards"]), (4, 4))
        self.assertEqual(
            (state["first_check_active"], state["final_active"], state["final_frozen"]),
            (1, 0, 0),
        )
        self.assertTrue(
            all(state[k] for k in ("stock", "old_enabled", "removed", "same_units"))
        )
        self.assertFalse(state["synchronized"] or DATA["rollback_pending"])
        m = state["model"]
        self.assertTrue(m["ok"])
        self.assertEqual(
            (m["http_status"], m["prompt_tokens"], m["completion_tokens"]),
            (200, 371, 64),
        )
        previous = json.loads(
            (DOCS / "gb202-drain49-20261219.json").read_text(encoding="utf-8")
        )
        self.assertEqual(
            m["content_sha256"], previous["return"]["model"]["content_sha256"]
        )
