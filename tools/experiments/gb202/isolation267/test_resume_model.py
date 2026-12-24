# SPDX-License-Identifier: MIT
"""B51-shaped synthetic isolation checks without system or network access."""
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

here = Path(__file__).resolve().parent
sys.path[:0] = [str(here), str(here.parent / "live19")]
from fanout import publish
from resume_model import MS, Snapshot, resume_ready


def checks(**changes):
    result = {name: True for name in
              ("rules", "authorization", "gateway", "recovery", "contexts", "delivery")}
    result.update(changes)
    return result


TRACES = (
    dict(name="b52", fresh=107245571, ready=173565968, frame=173653124,
         synthetic_until=190000000,
         writes=((185834093, 185903566), (185912775, 185941693),
                 (185946604, 185968566), (185972080, 185992133))),
    dict(name="b53", fresh=133637649, ready=199914976, frame=199969347,
         synthetic_until=214000000,
         writes=((212853856, 212927473), (212937845, 212970409),
                 (212976149, 213028356), (213033056, 213058625))),
)


class ResumeModelTests(unittest.TestCase):
    def snapshot(self, **changes):
        values = dict(generation=7, fresh_enter_ns=10_000 * MS,
                      fresh_end_ns=10_149 * MS, after_fresh_end_ns=10_150 * MS,
                      fingerprint="full-state-A")
        values.update(changes)
        return Snapshot(**values)

    def writes(self):
        return {"0": [355 * MS, 356 * MS], "1": [357 * MS, 358 * MS],
                "2": [359 * MS, 360 * MS], "3": [361 * MS, 362 * MS]}

    def trace(self, trace):
        return dict(writes={str(index): list(write)
                            for index, write in enumerate(trace["writes"])},
                    fresh_begin_ns=trace["fresh"], ready_ns=trace["ready"],
                    frame_begin_ns=trace["frame"], hold_begin_ns=0)

    def resume(self, snapshot=None, **changes):
        values = dict(
            snapshot=snapshot or self.snapshot(), ranks=("0", "1", "2", "3"),
            writes=self.writes(), frame_begin_ns=355 * MS,
            fresh_begin_ns=200 * MS, ready_ns=355 * MS, hold_begin_ns=100 * MS,
            until_ns=400 * MS, generation=7, current_fingerprint="full-state-A",
            checks=checks())
        values.update(changes)
        return resume_ready(**values)

    def test_full_state_is_still_required(self):
        self.assertTrue(self.resume())
        self.assertFalse(self.resume(current_fingerprint="full-state-B"))
        self.assertFalse(self.resume(snapshot=self.snapshot(full=False)))
        self.assertFalse(self.resume(checks=checks(recovery=False)))

    def test_boottime_uses_the_read_after_fresh_end(self):
        late_read = self.snapshot(fresh_end_ns=10_179 * MS,
                                  after_fresh_end_ns=10_180 * MS)
        self.assertFalse(self.resume(snapshot=late_read))
        exact = self.snapshot(after_fresh_end_ns=10_180 * MS)
        self.assertFalse(self.resume(snapshot=exact))
        inside = self.snapshot(after_fresh_end_ns=10_180 * MS - 1)
        self.assertTrue(self.resume(snapshot=inside))

    def test_fresh_begin_deadline_is_strict_for_every_rank_and_edge(self):
        for rank in ("0", "1", "2", "3"):
            for lo, hi in ((399 * MS, 400 * MS), (400 * MS, 401 * MS)):
                with self.subTest(rank=rank, lo=lo, hi=hi):
                    writes = self.writes()
                    writes[rank] = [lo, hi]
                    self.assertFalse(self.resume(writes=writes, until_ns=500 * MS))

    def test_publication_frame_follows_ready_and_precedes_writes(self):
        self.assertTrue(self.resume())
        with self.assertRaises(ValueError):
            self.resume(frame_begin_ns=354 * MS)
        self.assertFalse(self.resume(frame_begin_ns=356 * MS))

    def test_hold_ttl_is_independent_of_freshness_and_publication(self):
        writes = self.writes()
        self.assertTrue(self.resume(hold_begin_ns=100 * MS, writes=writes))
        self.assertFalse(self.resume(hold_begin_ns=0, writes=writes))
        self.assertFalse(self.resume(hold_begin_ns=12 * MS))

    def test_until_bounds_both_ends_of_each_write(self):
        self.assertFalse(self.resume(until_ns=362 * MS))
        self.assertFalse(self.resume(until_ns=361 * MS))

    def test_clock_epoch_offsets_do_not_change_the_decision(self):
        for enter in (0, 900_000_000 * MS):
            for offset in (0, 500_000_000 * MS):
                with self.subTest(enter=enter, offset=offset):
                    snapshot = self.snapshot(fresh_enter_ns=enter,
                        fresh_end_ns=enter + 149 * MS,
                        after_fresh_end_ns=enter + 150 * MS)
                    writes = {rank: [lo + offset, hi + offset]
                              for rank, (lo, hi) in self.writes().items()}
                    self.assertTrue(self.resume(snapshot=snapshot, writes=writes,
                        frame_begin_ns=355 * MS + offset,
                        fresh_begin_ns=200 * MS + offset, ready_ns=355 * MS + offset,
                        hold_begin_ns=100 * MS + offset, until_ns=400 * MS + offset))

    def test_unknown_end_and_b51_without_positive_frame_fail_closed(self):
        incomplete = self.snapshot(fresh_end_ns=None, after_fresh_end_ns=None)
        self.assertFalse(self.resume(snapshot=incomplete, ready_ns=None, writes={}))
        self.assertFalse(self.resume(snapshot=self.snapshot(fresh_end_ns=None)))
        self.assertFalse(self.resume(snapshot=self.snapshot(after_fresh_end_ns=None)))
        for rank in ("0", "1", "2", "3"):
            for edge in (0, 1):
                with self.subTest(rank=rank, edge=edge):
                    writes = self.writes()
                    writes[rank][edge] = None
                    self.assertFalse(self.resume(writes=writes))

    def test_real_fanout_rejects_the_last_rank_and_closes_the_group(self):
        ranks = ("0", "1", "2", "3")
        writers = {rank: Mock() for rank in ranks}
        for writer in writers.values():
            writer.send.return_value = 1
        close = Mock()
        ticks = iter((355 * MS, 356 * MS, 357 * MS, 358 * MS,
                      359 * MS, 360 * MS, 361 * MS, 400 * MS)).__next__
        with self.assertRaises(ValueError):
            publish(ranks, writers, SimpleNamespace(permille=1000, reason="test"),
                    7, 355 * MS, 400 * MS, ticks, close)
        close.assert_called_once_with()
        observed = self.writes()
        del observed["3"]
        self.assertFalse(self.resume(writes=observed))

    def test_b52_b53_have_ready_before_publication_begin(self):
        for trace in TRACES:
            with self.subTest(trace=trace["name"]):
                self.assertTrue(self.resume(**self.trace(trace),
                                            until_ns=trace["synthetic_until"]))

    def test_raw_traces_are_partial_without_until_or_ready(self):
        for trace in TRACES:
            with self.subTest(trace=trace["name"]):
                known_deadline = min(trace["fresh"] + 200 * MS,
                                     trace["frame"] + 200 * MS, 350 * MS)
                self.assertTrue(all(hi < known_deadline
                                    for lo, hi in trace["writes"]))
                self.assertFalse(self.resume(**self.trace(trace), until_ns=None))
        self.assertFalse(self.resume(ready_ns=None))
        incomplete = self.trace(TRACES[0])
        incomplete.update(ready_ns=None, until_ns=None)
        self.assertFalse(self.resume(**incomplete))
        self.assertFalse(self.resume(**self.trace(TRACES[0]),
            snapshot=self.snapshot(after_fresh_end_ns=None),
            until_ns=TRACES[0]["synthetic_until"]))

    def test_empty_fingerprints_are_rejected(self):
        for empty in ("", " ", None):
            with self.subTest(empty=empty):
                self.assertFalse(self.resume(snapshot=self.snapshot(fingerprint=empty),
                                             current_fingerprint=empty))
                self.assertFalse(self.resume(current_fingerprint=empty))

    def test_invalid_snapshot_and_generation_are_rejected(self):
        with self.assertRaises(ValueError):
            self.resume(snapshot=self.snapshot(fresh_end_ns=10_151 * MS))
        with self.assertRaises(ValueError):
            self.resume(frame_begin_ns=201 * MS)
        with self.assertRaises(ValueError):
            self.resume(generation=8)


if __name__ == "__main__":
    unittest.main()
