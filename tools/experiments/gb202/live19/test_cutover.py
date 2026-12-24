"""CUTOVER5. Exercise the admission registry, control slot and phases offline."""
from pathlib import Path
import sys
import unittest

here = Path(__file__).resolve().parent
sys.path[:0] = [str(here), str(here.parent / "isolate64")]
from control_slot import ControlSlot
from operator_cutover import audit_cutover
from window_budget import ARCHIVE
from phases import Phases, LIMIT_NS
from stage_reasons import stage_reasons
from test_account68 import Feed, PID, GEN
from test_control_slot import OK


class Cutover(unittest.TestCase):
    def setUp(self):
        self.feed = Feed()
        self.a = self.feed.admission
        self.a.revision = 8
        self.a.admitted, self.a.completed, self.a.unknown = 623, 621, 2
        self.original = self.feed()
        self.a.admitted, self.a.completed, self.a.unknown = 946, 942, 4
        self.prepared = self.feed()

    def edge(self):
        return Phases(PID, GEN, self.feed, window=ARCHIVE, prepared=self.prepared)

    def stage(self):
        sample = self.feed()
        self.assertEqual(stage_reasons(*sample, self.original[0], self.prepared[0]), [])
        self.prepared = sample

    def proof(self, row):
        return PID, GEN, row["at"], row["unknown"]

    def test_from_open_to_public_traffic_again(self):
        stage = self.prepared[0]
        self.a.admitted, self.a.completed, self.a.unknown = 1057, 1051, 6
        for _ in range(17):
            self.a.finish(self.feed.request(), True)
        a, b = self.feed.request(), self.feed.request()
        self.feed.pending = 1
        self.stage()
        ready = self.prepared[0]
        self.stage()
        launch = self.prepared[0]
        trace = self.edge()
        edge = trace.cutoff
        self.assertEqual((edge["admitted"], edge["completed"], edge["unknown"],
                          edge["active"], edge["pending"]), (1076, 1068, 6, 2, 1))
        # One more request wins the race just before the maintenance marker.
        c = self.feed.request()
        self.assertEqual(self.feed.close(trace), "draining")
        first = trace.last
        closed = lambda: (self.feed.interval, b"503")
        self.assertEqual(self.a.decide(closed), (None, b"503"))
        for token in (a, b, c):
            self.a.finish(token, True)
            self.assertEqual(trace.step(), "draining")
        self.feed.pending = 0
        self.assertEqual(trace.step(), "idle")
        idle = trace.isolated
        self.assertEqual((idle["revision"], idle["admitted"], idle["completed"],
                          idle["unknown"], idle["refused"]), (9, 1077, 1071, 6, 1))
        # Simulated independent delivery and isolation evidence at idle.
        self.assertEqual(self.a.decide(closed), (None, b"503"))
        self.assertEqual(trace.step(), "idle")
        self.assertEqual(trace.isolated, idle)
        self.assertGreater(trace.last["at"], idle["at"])
        baseline = trace.last
        self.assertEqual(trace.step("headers", self.proof(idle)), "headers")
        slot = ControlSlot()
        token, refusal = slot.decide(self.a, closed, pending=self.feed.pending,
                                     match=lambda lease, rev: lease == idle["interval"] and rev == 9)
        self.assertIsNone(refusal)
        self.assertEqual(trace.step("body", True), "body")
        before_body = trace.last
        self.assertEqual(trace.step("delivered", OK), "finishing")
        self.a.finish(token, True)
        self.assertEqual(trace.step(), "delivered")
        self.assertEqual(trace.step("settled", True), "settled")
        settled = trace.last
        self.assertEqual((settled["admitted"], settled["completed"], settled["unknown"]),
                         (1078, 1072, 6))
        self.assertEqual(trace.step(), "settled")
        sealed = trace.last
        self.feed.interval = None
        self.a.finish(self.feed.request(), False)
        self.feed.request()
        self.feed.pending = 1
        self.assertEqual(trace.step("opened"), "opened")
        self.assertEqual((trace.last["revision"], trace.last["unknown"]), (10, 7))
        self.assertEqual(trace.cutoff, edge)
        self.assertEqual((self.original[0]["unknown"], self.prepared[0]["unknown"]), (2, 6))

        # Replay the actual snapshots using the same function as the operator.
        # Health reads after reopening must not count as additional controls.
        before = self.feed()[0]
        for _ in range(2):
            self.a.finish(self.feed.request(), True)
        rows = {
            "ready-bound": dict(history=[stage, ready]),
            "launch-bound": dict(history=[ready, launch]),
            "closed-bound": dict(history=[launch, edge], first=first),
            "drained": dict(row=idle),
            "baseline": dict(row=baseline),
            "before-body": dict(row=before_body),
            "settled": dict(row=settled),
            "success": dict(sealed=sealed, opened=trace.last),
            "restored": dict(before=before, demand_gate=self.feed()[0],
                             gate=self.feed()[0], new_demand=True),
        }
        cfg = dict(PROXY=PID, APPGEN=GEN, floor=self.original[0], last_seen=self.original[0])
        self.assertEqual(audit_cutover(rows, cfg),
                         dict(historical=6, since_prepare=4, before_close=1,
                              drained=3, control_delivered=1, after_open=1))

    def test_latest_preparation_is_the_floor_for_cutoff(self):
        self.a.admitted, self.a.completed, self.a.unknown = 1057, 1051, 6
        self.stage()
        self.a.unknown, self.a.completed = 5, 1052
        with self.assertRaises(ValueError):
            self.edge()

    def test_close17_open_delta_cannot_identify_the_request_or_prove_idle(self):
        # Replay the two aggregate boundaries. Token identities, timing and
        # the later closure are simulated. No live request data is used.
        histories = []
        for lost_in_prior_batch in (True, False):
            feed = Feed()
            app = feed.admission
            app.revision, app.refused = 18, 16
            app.admitted, app.completed, app.unknown = 2668, 2647, 21
            old = [feed.request() for _ in range(3)]
            floor = feed()[0]
            new = [feed.request() for _ in range(187)]
            lost, live = (old[0], new[-1]) if lost_in_prior_batch else (new[0], old[-1])
            for token in old + new:
                if token is not live:
                    app.finish(token, token is not lost)

            last = floor
            history = []
            for _ in range(5):
                prepared = feed()
                self.assertEqual(stage_reasons(*prepared, floor, last), [])
                last = prepared[0]
                history.append(last)
            histories.append(history)
            self.assertEqual((last["admitted"], last["completed"], last["active"],
                              last["unknown"]), (2858, 2835, 1, 22))
            trace = Phases(PID, GEN, feed, window=ARCHIVE, prepared=prepared)
            self.assertEqual(feed.close(trace), "draining")
            app.finish(live, False)
            with self.assertRaises(ValueError):
                trace.step()
            self.assertEqual(trace.phase, "failed")
        self.assertEqual(histories[0], histories[1])

    def test_history_can_move_again_after_ready(self):
        self.a.admitted, self.a.completed, self.a.unknown = 1057, 1051, 6
        self.stage()
        self.a.admitted, self.a.completed, self.a.unknown = 1209, 1200, 9
        trace = self.edge()
        self.assertEqual(trace.cutoff["unknown"], 9)
        with self.assertRaises(ValueError):
            _ = trace.isolated
        self.assertEqual(self.feed.close(trace), "idle")
        self.assertEqual(trace.isolated["completed"], 1200)
        self.assertEqual(trace.step("headers", self.proof(trace.isolated)), "headers")

    def test_cannot_reuse_open_or_stale_evidence(self):
        for kind in ("missing", "prepared", "edge", "other", "counter"):
            with self.subTest(kind=kind):
                self.setUp()
                trace = self.edge()
                self.assertEqual(self.feed.close(trace), "idle")
                proof = {"missing": None, "prepared": self.proof(self.prepared[0]),
                         "edge": self.proof(trace.cutoff),
                         "other": (PID, "b"*32, trace.last["at"], 4),
                         "counter": (PID, GEN, trace.last["at"], 2)}[kind]
                with self.assertRaises(ValueError):
                    trace.step("headers", proof)
                self.assertEqual(trace.phase, "failed")

    def test_unknown_at_edge_during_drain_or_under_control_invalidates_trace(self):
        for when in ("edge", "draining", "idle", "body"):
            with self.subTest(when=when):
                self.setUp()
                token = self.feed.request()
                trace = self.edge()
                if when == "edge":
                    self.a.finish(token, False)
                    with self.assertRaises(ValueError):
                        self.feed.close(trace)
                else:
                    self.assertEqual(self.feed.close(trace), "draining")
                    self.a.finish(token, when != "draining")
                    if when != "draining":
                        self.assertEqual(trace.step(), "idle")
                        if when == "body":
                            trace.step("headers", self.proof(trace.last))
                            token, _ = ControlSlot().decide(
                                self.a, lambda: (self.feed.interval, b"503"),
                                pending=0, match=lambda *_: True)
                            trace.step("body", True)
                            self.a.finish(token, False)
                        else:
                            self.a.completed -= 1
                            self.a.unknown += 1
                    with self.assertRaises(ValueError):
                        trace.step()
                with self.assertRaises(ValueError):
                    trace.step()
                self.assertEqual(trace.phase, "failed")

    def test_first_read_must_extend_latest_history(self):
        for field in ("unknown", "completed", "admitted", "revision", "pid", "generation",
                      "at", "slow", "closed"):
            with self.subTest(field=field):
                self.setUp()
                old, lo, hi = self.prepared
                if field == "unknown":
                    self.a.unknown -= 1
                    self.a.completed += 1
                elif field == "completed":
                    self.a.completed -= 1
                    self.a.unknown += 1
                elif field == "admitted":
                    old.update(admitted=947, active=1)
                elif field == "at":
                    self.feed.at -= 1_000_000
                elif field == "slow":
                    self.prepared = (old, lo, lo + LIMIT_NS)
                elif field == "closed":
                    old["interval"] = [lo, hi + 1]
                else:
                    old[field] = "f"*32 if field == "generation" else old[field]+1
                with self.assertRaises(ValueError):
                    self.edge()


if __name__ == "__main__":
    unittest.main()
