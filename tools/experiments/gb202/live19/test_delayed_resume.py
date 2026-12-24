"""One synthetic GPU0 transcript. No transport, devices or real grants."""
import hashlib
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

here = Path(__file__).resolve().parent
sys.path[:0] = [str(here), str(here.parent / "isolate64"), str(here.parents[2])]
from test_phases import Feed, PID, GEN, LEASE, OK
import client_hold
from window_budget import ARCHIVE
from phases import Phases
from fleet_drain import _commands, _record_bytes
from fleet_geometry import FleetGeometry
from inference_control import RequestGate, Policy


class DelayedResume(unittest.TestCase):
    # Only the counts are observations. Identity, times, lease and all
    # transitions after reconciliation are synthetic.
    floor = dict(open=True, revision=8, at=100_000, admitted=946, completed=942,
                 refused=4, unknown=4, active=0, pending=0)

    def test_change_requires_independent_reconciliation(self):
        old = dict(self.floor, at=50_000, admitted=623, completed=621, unknown=2)
        old_proof = (PID, GEN, old["at"], 2)
        for baseline, proof in ((old, old_proof), (self.floor, old_proof), (self.floor, None)):
            with self.subTest(baseline=baseline, proof=proof), self.assertRaises(ValueError):
                feed = Feed()
                feed.row.update(revision=8, admitted=946, completed=942, refused=4, unknown=4)
                Phases.from_floor(PID, GEN, feed, window=ARCHIVE, floor=baseline, reconciled=proof)

    def test_gateway_lags_client_and_next_drain_proves_work(self):
        self.replay()
        for bad in (dict(previous=0), dict(held=2), dict(total=1), dict(total=3)):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.replay(**bad)

    def replay(self, previous=None, held=1, total=2):
        feed = Feed()
        feed.row.update(revision=8, admitted=946, completed=942, refused=4, unknown=4)
        phases = Phases.from_floor(PID, GEN, feed, window=ARCHIVE, floor=self.floor,
                                   reconciled=(PID, GEN, self.floor["at"], 4))
        feed.row.update(interval=list(LEASE), revision=9)
        self.assertEqual(phases.step(lease=LEASE), "idle")
        frames = [dict(start_ns=2_001_000, end_ns=2_001_001,
                       sequences={"0": 2}, duty=[1000])]
        panel = FleetGeometry.select(panel_mode="compact").tiles_per_attempt

        def publish(action, epoch, sample):
            frames.append(dict(start_ns=phases.end+1, end_ns=phases.end+2,
                               sequences={"0": len(frames)+2}, duty=[action.permille],
                               writes={"0": [phases.end+1, phases.end+2]}, epoch=epoch))

        def idle():
            return SimpleNamespace(running=0, waiting=0, ttft_ms=None, itl_ms=None,
                                   kv_fraction=0.1, prefill=False, decoding=False)

        gate = RequestGate(publish, Policy(), clock=lambda: phases.end)
        self.assertEqual(phases.step("headers"), "headers")
        feed.row.update(admitted=947, active=1)
        ticket, = gate.arrive()
        self.assertEqual(phases.step("body", True), "body")
        gate.payload(ticket)
        report = dict(OK, body_ns=4_100_000, headers_ns=4_200_000,
                      content_first_ns=4_300_000, done_ns=4_400_000,
                      body_end_ns=4_500_000, eof_ns=4_600_000, finish_ns=4_700_000)
        self.assertEqual(phases.step("delivered", report), "finishing")
        finishing = phases.end
        feed.gap = 40_000_000
        # The sampler alone would see enough idle time to grant a full duty.
        for _ in range(10):
            self.assertEqual(phases.step(), "finishing")
            self.assertEqual(gate.observe(idle, raise_on_error=True).permille, 0)
        self.assertEqual(phases.end - finishing, 400_000_000)
        feed.row.update(completed=943, active=0)
        self.assertEqual(phases.step(), "delivered")
        self.assertEqual(phases.end - finishing, 440_000_000)
        self.assertEqual(gate.observe(idle, raise_on_error=True).permille, 0)
        self.assertEqual(phases.step("settled", True), "settled")
        settled = phases.end
        before = len(frames)
        gate.end(ticket)
        self.assertEqual(len(frames), before)
        for _ in range(10):
            self.assertEqual(phases.step(), "settled")
            gate.observe(idle, raise_on_error=True)
        self.assertFalse(gate.failed)
        self.assertTrue(all(f["duty"] == [0] for f in frames[1:-1]))
        self.assertEqual(frames[-1]["duty"], [1000])
        grant = frames[-1]["start_ns"]
        self.assertGreater(grant, settled)
        self.assertEqual(phases.step(), "settled")
        # Observe the next zero-duty frame without sending another request.
        stop = phases.end + 1
        last = len(frames) + 2
        old = (2_050_000, 2_060_000, 2_100_000)
        fresh = (grant+3, grant+4, grant+5)
        ledger = [old, fresh]
        if previous is None:
            previous = old[2]
        raw = f"NRESUME1 2 {old[2]} {old[0]} 0\n"
        for seq in range(3, last-1):
            at = frames[seq-2]["start_ns"]
            tiles = panel * (held if seq == 4 else 1)
            raw += f"NDRAIN2 {seq} {at+2} {old[0]} {old[1]} {old[2]} {at+3} {tiles} {GEN}\n"
        raw += f"NRESUME1 {last-1} {fresh[2]} {fresh[0]} {previous}\n"
        ack = f"NDRAIN2 {last} {stop+2} {fresh[0]} {fresh[1]} {fresh[2]} {stop+3} {total*panel} {GEN}\n"
        output = (raw + ack).encode()

        def wait(timeout, seq, reads, *, return_when_ready):
            self.assertTrue(timeout > 0 and return_when_ready)
            self.assertEqual(seq, {"0": last})
            reads["0"] = dict(read_ns=stop+4, end_offset=len(output),
                              line_sha256=hashlib.sha256(ack.encode()).hexdigest())

        observer = SimpleNamespace(arm=lambda: None, wait=wait)
        with patch.object(client_hold, "_read_output", return_value=output), \
                patch.object(client_hold, "perf_counter_ns", return_value=stop+5):
            _, reads = client_hold.hold_for_body(
                gate, observer, frames, {"0": None}, {"0": GEN},
                deadline_ns=stop+1_000_000, check=lambda: True)
        commands = _commands(frames, 0, "0")
        events, counts = _record_bytes(output, commands, generation=GEN)
        self.assertEqual(events.keys(), commands.keys())
        self.assertEqual(events[last-1][2], events[last-2][3])
        self.assertEqual(tuple(events[last][1:4]), fresh)
        self.assertEqual(reads["0"]["tiles"], counts[last])
        # The HOLD validator sets a minimum. This transcript has exactly
        # one independently specified panel between grant and drain.
        completed = [item for item in ledger if grant <= item[0] <= item[2] <= stop]
        if counts[last] - counts[last-2] != panel * len(completed):
            raise ValueError("unconfirmed work delta")
        feed.row.update(interval=None, revision=10, admitted=948, active=1)
        self.assertEqual(phases.step("opened"), "opened")
        self.assertEqual((phases.last["completed"], phases.last["unknown"]), (943, 4))


if __name__ == "__main__":
    unittest.main()
