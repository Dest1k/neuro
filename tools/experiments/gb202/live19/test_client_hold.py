"""One real C++ InferenceGate with a simulated callback. No model or GPU."""
from contextlib import ExitStack
from pathlib import Path
import secrets
import select
import subprocess
import sys
import tempfile
from time import perf_counter_ns as now
import unittest

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[2])]
from client_hold import hold_for_body
from drain_observation import observe
from fleet_drain import _commands, _record_bytes
from inference_control import Decision, InferencePipe, Policy, RequestGate


def signal(proc, expected):
    if (not select.select([proc.stderr], [], [], 2)[0] or
            proc.stderr.readline() != expected):
        raise RuntimeError("no response from CPU fixture")


worker = None


class Live19(unittest.TestCase):
    def run_case(self, fault=None, before_body=None):
        if not worker:
            self.skipTest("pass the compiled CPU worker as argument")
        with ExitStack() as stack:
            root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
            path = root / "output"
            out = stack.enter_context(path.open("xb", buffering=0))
            pipe = stack.enter_context(InferencePipe().owned())
            generation = secrets.token_hex(16)
            proc = stack.enter_context(subprocess.Popen(
                [worker, generation], stdin=pipe.reader, stdout=out,
                stderr=subprocess.PIPE, bufsize=0))
            pipe.child_started()
            stack.callback(lambda: proc.kill() if proc.poll() is None else None)
            signal(proc, b"ready\n")
            frames, outputs = [], {"0": path}
            observer = stack.enter_context(observe(outputs))

            def publish(action, epoch, sample):
                start = now()
                seq = pipe.send(action)
                end = now()
                frames.append(dict(start_ns=start, end_ns=end, writes={"0": [start, end]},
                                   sequences={"0": seq}, duty=[action.permille], epoch=epoch))

            def check():
                if proc.poll() is not None or fault == "revoked":
                    raise RuntimeError("lost worker or revoked")
                return fault != "lost"

            gate = RequestGate(publish, Policy())
            publish(Decision(1000, False, "test"), 0, None)
            signal(proc, b"issued\n")
            generations = {"0": generation}
            if fault == "foreign":
                generations["0"] = ("0" if generation[0] != "0" else "1") + generation[1:]

            def interim():
                self.ticket, self.reads = hold_for_body(
                    gate, observer, frames, outputs, generations, check=check,
                    deadline_ns=now() + (0 if fault == "late" else 350_000_000))
                self.released = now()

            self.released = None
            if fault:
                with self.assertRaises((ValueError, RuntimeError, TimeoutError)):
                    (before_body or (lambda f: f()))(interim)
                self.assertIsNone(self.released)
                self.assertEqual(frames[-1]["duty"], [0])
                return
            if before_body:
                before_body(interim)
            else:
                interim()
            self.assertEqual(self.reads["0"]["tiles"], 61440)
            self.assertLessEqual(self.reads["0"]["read_ns"], self.released)
            # Fake completed delivery and idle only here, in the CPU fixture.
            gate.end(self.ticket)
            publish(Decision(1000, False, "test"), 1, None)
            signal(proc, b"issued\n")
            self.assertEqual(proc.wait(timeout=2), 0)
            events, snapshots = _record_bytes(path.read_bytes(), _commands(frames, 0, "0"),
                                               generation=generation)
            self.assertEqual(list(events), [2, 3, 4])
            self.assertEqual(snapshots[3], 61440)
            self.assertLessEqual(self.ticket.request_in_ns, events[2][0])
            self.assertEqual(events[2][0], events[3][3])
            self.assertEqual(events[3][3], events[4][2])
            self.assertLessEqual(self.released, events[4][1])

    def test_in_flight(self):
        self.run_case()

    def test_refusal(self):
        for fault in ("foreign", "late", "revoked", "lost"):
            with self.subTest(fault=fault):
                self.run_case(fault)

    def test_previous_cycle_is_insufficient(self):
        for fault in ("no_resume", "unchanged", "expired", None):
            with self.subTest(fault=fault):
                self.cycle_case(fault)

    def cycle_case(self, fault):
        # A new grant without a completed panel must not recycle a prior ACK.
        from unittest.mock import patch
        from types import SimpleNamespace
        import hashlib
        gen = "c" * 32
        first = b"NRESUME1 2 50 40 0\n"
        previous = f"NDRAIN2 3 65 40 42 50 70 61440 {gen}\n".encode()
        resumed = b"NRESUME1 4 90 84 50\n"
        if fault == "no_resume":
            resumed = b""
        times = "84 86 90" if resumed else "40 42 50"
        tiles = 61440 if fault in ("unchanged", "no_resume") else 122880
        t = 350_000_100 if fault == "expired" else 100
        ack = f"NDRAIN2 5 {t+2} {times} {t+3} {tiles} {gen}\n".encode()
        raw = first + previous + resumed + ack
        frames = [dict(start_ns=t, end_ns=t+1, writes={"0": [t, t+1]},
                       sequences={"0": n}, duty=[duty], epoch=2)
                  for n, (t, duty) in enumerate([(30, 1000), (60, 0), (80, 1000)], 2)]

        def arrive():
            frames.append(dict(start_ns=t, end_ns=t+1, writes={"0": [t, t+1]},
                               sequences={"0": 5}, duty=[0], epoch=2))
            return [SimpleNamespace(epoch=2, request_in_ns=t-1)]

        def wait(_, seq, reads, **kw):
            reads["0"] = dict(read_ns=t+4, end_offset=len(raw),
                              line_sha256=hashlib.sha256(ack).hexdigest())

        def attempt():
            return hold_for_body(SimpleNamespace(arrive=arrive, failed=False),
                                 SimpleNamespace(arm=lambda: None, wait=wait), frames,
                                 {"0": None}, {"0": gen}, deadline_ns=t+100, check=lambda: True)

        with patch("client_hold.perf_counter_ns", return_value=t+5), \
                patch("client_hold._read_output", return_value=raw):
            if fault is None:
                self.assertEqual(attempt()[1]["0"]["tiles"], 122880)
                return
            reason = "positive grant" if fault == "expired" else "current run"
            with self.assertRaisesRegex(ValueError, reason):
                attempt()


if __name__ == "__main__":
    worker = sys.argv.pop(1)
    unittest.main()
