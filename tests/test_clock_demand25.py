"""Synthetic, already aggregated records. No requests, telemetry DB or sockets."""

import unittest
from datetime import datetime, timezone

from tools import clock_demand25 as d


def point(t, *, active=0, epoch=0, gen=0):
    v = {k + d.ENGINE: "0.0" for k in d.PAIR + d.COUNTERS}
    v.update({k: "0.0" for k in d.FINISHED})
    v["process_start_time_seconds"] = "1"
    v[d.COUNTERS[1] + d.ENGINE] = str(gen)
    m = {
        "active_count": active,
        "queued_count": 0,
        "unknown_count": 0,
        "miner_paused": False,
        "miner_running": True,
        "srb_state": "running",
        "gpu_unknown": False,
        "stop_failed": False,
        "miner_generation": 2,
        "runtime_generation": 3,
        "idle_remaining": None,
        "idle_epoch": epoch,
    }
    return {
        "m": m,
        "v": v,
        "ts": datetime.fromtimestamp(t, timezone.utc).isoformat(),
        "duration": 0.5,
        "bad": False,
        "omitted": 1,
    }


class AggregateTest(unittest.TestCase):
    def test_epoch_and_engine_are_insufficient(self):
        r = d.summarize(
            [
                point(0, active=1),
                point(10),
                point(20),
                point(30, epoch=1),
                point(40, epoch=1, gen=2),
            ]
        )
        self.assertEqual(
            (r["engine_idle"], r["both"], r["unchanged_to_zero"]), (5, 4, 1)
        )
        self.assertEqual((r["sampled"]["max"], r["stable"]["max"]), (29.5, 9.5))
        self.assertEqual((r["stable"]["runs"], r["changed_edges"]), (3, 2))

    def test_no_interpolation(self):
        for op in (
            lambda x: x["v"].pop(d.PAIR[1] + d.ENGINE),
            lambda x: x["v"].update({d.PAIR[1] + d.ENGINE: "nan"}),
            lambda x: x["m"].update(unknown_count=False),
            lambda x: x.update(bad=True),
            lambda x: x.update(duration=10),
        ):
            p = point(10)
            op(p)
            r = d.summarize([point(0), p, point(20), point(40)])
            self.assertEqual((r["usable"], r["stable"]["single"]), (3, 3))

    def test_boundaries(self):
        with self.assertRaises(ValueError):
            d.summarize([point(10), point(9)])
        for k, v in [
            ("miner_paused", True),
            ("stop_failed", True),
            ("unknown_count", 1),
            ("queued_count", 2),
        ]:
            p = point(0)
            p["m"][k] = v
            self.assertEqual(d.summarize([p])["stable"]["runs"], 0)
