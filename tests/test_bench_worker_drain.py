"""Replay synthetic host records. No CUDA, subprocess or networking."""
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from bench_worker_drain import plain_summary, summary


class WorkerTests(unittest.TestCase):
    def setUp(self):
        self.log = Path(self.enterContext(tempfile.TemporaryDirectory())) / "output"
        self.text = ("NRESUME1 50 230 195 0\nNDRAIN1 51 310 242 248 290 312\n"
                     "NDRAIN1 52 340 242 248 290 341\nNRESUME1 54 650 620 290\n")
        self.frames = {50: (100, 102, 1000), 51: (265, 270, 0), 52: (320, 325, 0),
                       53: (530, 535, 0), 54: (600, 610, 1000), 55: (700, 701, 0)}
        self.requests = [(260, 51, 470)]

    def test_plain_plateau_and_return_never_claim_drain(self):
        requests = [(100, 51, 160_000_000)]
        frames = {51: (110, 130, 0), 52: (165_000_000, 170_000_000, 1000)}
        text = ("NPROG1 100 0 1000\nNPROG1 50000000 61440 0\n"
                "NPROG1 100000000 61440 0\nNPROG1 200000000 122880 1000\n")
        self.log.write_text(text)
        result = plain_summary(self.log, frames, requests)
        self.assertIsNone(result["drain_ok"])
        self.assertEqual(result["observed_plateaus"],
                         [dict(samples=2, held_tiles=61440, first_resumed_tiles=122880)])
        for bad in (text.replace("61440 0", "61440 10"),
                    text.replace("100000000 61440", "100000000 122880"),
                    text.replace("122880", "61440"),
                    text + self.text, text.replace("NPROG1 500", "NPROG2 500")):
            self.log.write_text(bad)
            with self.assertRaises(ValueError):
                plain_summary(self.log, frames, requests)
        self.log.write_text(text)
        frames[52] = (120_000_000, 130_000_000, 1000)
        with self.assertRaises(ValueError):
            plain_summary(self.log, frames, requests)

    def test_times_start_at_ingress_and_include_inflight_work(self):
        self.log.write_text(self.text)
        result = summary(self.log, self.frames, self.requests)
        for key, ns in dict(publish=10, hold_seen=50, work_tail=30, drain=52,
                            idle_return=180, grant_to_done=50).items():
            self.assertEqual(result[key + "_ms"]["max"], ns / 1e6)

    def test_reject_early_grant_unknown_heartbeat_and_late_work(self):
        for text in (self.text.replace("620", "590"), self.text.replace("51 ", "62 "),
                     self.text.replace("620 290", "620 410"),
                     self.text.replace("290 341", "318 341"), self.text + self.text):
            self.log.write_text(text)
            with self.assertRaises((KeyError, ValueError)):
                summary(self.log, self.frames, self.requests)
        self.log.write_text(self.text)
        self.frames[52] = (320, 325, 1000)
        with self.assertRaises(ValueError):
            summary(self.log, self.frames, self.requests)


if __name__ == "__main__":
    unittest.main()
