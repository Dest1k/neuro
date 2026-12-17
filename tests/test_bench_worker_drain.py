"""Replay synthetic host records. No CUDA, subprocess or networking."""
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from bench_worker_drain import summary


class WorkerTests(unittest.TestCase):
    def setUp(self):
        self.log = Path(self.enterContext(tempfile.TemporaryDirectory())) / "output"
        self.text = ("NRESUME1 50 230 195 0\nNDRAIN1 51 310 242 248 290 312\n"
                     "NDRAIN1 52 340 242 248 290 341\nNRESUME1 54 650 620 290\n")
        self.frames = {50: (100, 102, 1000), 51: (265, 270, 0), 52: (320, 325, 0),
                       53: (530, 535, 0), 54: (600, 610, 1000), 55: (700, 701, 0)}
        self.requests = [(260, 51, 470)]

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
