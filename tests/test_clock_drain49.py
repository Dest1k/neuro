"""Recompute the failed first observation and the restoration timeline offline."""

import csv
import json
import unittest
from pathlib import Path

DOCS = Path(__file__).resolve().parents[1] / "docs"
DATA = json.loads((DOCS / "gb202-drain49-20261219.json").read_text(encoding="utf-8"))
NS = 1_000_000_000


class ClockDrain49(unittest.TestCase):
    def test_bounds(self):
        r = DATA["first"]
        self.assertFalse(r["accepted"])
        self.assertFalse(r["valid"])
        self.assertEqual(
            {k for k, v in r["checks"].items() if not v}, {"rtt", "upper_ok"}
        )
        v, e, b = r["rtt_ns"], r["reserve_ns"], r["posted_ns"]
        x = r["hi_ns"] - 1 - e
        y = r["lo_ns"] + v + e
        self.assertEqual(x, 1095720866)
        self.assertEqual(y - x, r["server_span_ns"])
        self.assertEqual(v - (y - x) - b, r["slack_ns"])
        self.assertEqual((x + y - b - v) // 2 - e, r["center_low_ns"])
        self.assertEqual((x + y + 3 - v) // 2 + e, r["center_high_ns"])
        self.assertEqual((r["hi_ns"] - r["lo_ns"] + 1) // 2, r["uncertainty_ns"])
        self.assertEqual(v - 460_000_000, 47_331_741)
        self.assertEqual(r["hi_ns"] - NS, 103_695_233)
        self.assertLess(r["age_ns"], 1_300_000_000)
        self.assertIsNone(r["overlap_ok"])
        self.assertFalse(DATA["timesync_stop_intent"])

    def test_sensitivity_only(self):
        r = DATA["first"]
        with (DOCS / "gb202-clockfirst35-20261219.csv").open(
            encoding="utf-8", newline=""
        ) as f:
            history = list(csv.DictReader(f))
        # An illustrative reduction entirely before server receipt, not a measurement.
        savings = [
            int(s["bridge_connect_ready_ns"]) - int(s["bridge_tcp_end_ns"])
            for s in history
        ]
        self.assertEqual(savings, [128857372, 80945464])
        self.assertEqual([r["hi_ns"] - n for n in savings], [974837861, 1022749769])
        self.assertTrue(all(r["rtt_ns"] - n < 460_000_000 for n in savings))
        self.assertGreater(r["hi_ns"] - (r["rtt_ns"] - 460_000_000), NS)

    def test_gate_and_return(self):
        checks = DATA["socket_checks"]
        self.assertEqual(len(checks["switch"]), 2)
        for run in [checks["before"], *checks["switch"]]:
            self.assertEqual([k for k, _ in run[-2:]], ["paired", "paired"])
            self.assertLess(run[-1][1], 250_000_000)
        self.assertEqual(DATA["idle_samples"], 2)
        self.assertTrue(DATA["idle"]["complete"])
        self.assertFalse(any(v for k, v in DATA["idle"].items() if k != "complete"))
        times = DATA["offsets_ns"]
        order = ["applied", "drained", "opened", "health", "request", "confirmed"]
        seq = [times[k] for k in order]
        self.assertEqual(seq, sorted(set(seq)))
        self.assertGreater(seq[0], 0)
        self.assertEqual(times["opened"], 2009696633)
        self.assertEqual(times["confirmed"], 15638898327)
        self.assertLess(times["confirmed"], 300 * NS)
        state = DATA["return"]
        self.assertEqual(state["auth"], [200, 200, 401])
        self.assertTrue(
            all(state[k] for k in ("stock", "old_enabled", "removed", "same_units"))
        )
        self.assertEqual((state["tp_count"], state["miner_cards"]), (4, 4))
        self.assertFalse(state["synchronized"])
        self.assertFalse(DATA["rollback_pending"])
        model = state["model"]
        self.assertTrue(model["ok"])
        self.assertEqual(
            (model["http_status"], model["prompt_tokens"], model["completion_tokens"]),
            (200, 371, 64),
        )
        self.assertEqual(
            model["content_sha256"],
            "d2c0457690d2f359209d456eb50260d812927696116c9fe1eb08b444b49329d3",
        )
