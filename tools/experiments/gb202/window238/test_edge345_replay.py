# SPDX-License-Identifier: MIT
"""Independent EDGE345 checks on append-only byte streams and a simulated clock."""
from hashlib import sha256
import os
import struct
import subprocess
import sys
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import patch

REPO = os.environ.get("WINDOW238_EDGE345")
COMMIT = "067d416f119fda157f147d97133549c997550bd0"
MS = 1_000_000


def load(name, pin):
    path = f"tools/experiments/gb202/{name}/{name}.py"
    source = subprocess.check_output(["git", "-C", REPO, "show", f"{COMMIT}:{path}"])
    if sha256(source).hexdigest() != pin:
        raise ValueError("unexpected prototype")
    module = ModuleType(name)
    exec(compile(source, path, "exec", dont_inherit=True), vars(module))
    return module


class Streams:
    """One reader per progress descriptor. ACK has its own untouched queue."""
    pending = ready = False

    def __init__(self, gate, stalled=(0,)):
        self.gate = gate
        self.window = gate.GateWindow(5 * MS)
        self.now = 0
        self.rows = {k: b"10\n" if k in stalled else b"10\n11\n" for k in range(4)}
        self.tails = {20+k: (k, None) for k in self.rows}
        self.ack = [b"next"]
        self.frames = []
        self.prepared = False
        self.selected = []
        self.notifications = []
        self.reads = []
        self.stopped = self.revoked = False
        self.valid = True

    def prepare(self):
        self.prepared = True

    def claim(self, key):
        return self.gate.SoleConsumerAdapter(self).claim(key)

    def publish(self, key, at, suffix, mask=None):
        self.frames.append((key, at, suffix, self.gate.IN_MODIFY if mask is None else mask))

    def select(self, fds, _write, _except, timeout):
        fd, = fds
        self.selected.append(fd)
        end = self.now + round(timeout * 1e9)
        if not self.frames or self.frames[0][1] > end:
            self.now = end
            return [], [], []
        key, at, suffix, mask = self.frames.pop(0)
        if fd != 20 + key or at < self.now:
            raise AssertionError("incorrect stalled rank or clock")
        self.now = at
        self.rows[key] += suffix
        self.notice = struct.pack("=iIII", 1, mask, 0, 0)
        return [fd], [], []

    def read(self, fd, size):
        if fd not in self.tails or fd != self.selected[-1]:
            raise AssertionError("unexpected descriptor")
        self.notifications.append(fd)
        return self.notice[:size]

    def version(self, key):
        data = self.rows[key]
        self.reads.append((key, len(data)))
        return data

    def inspect(self):
        if not self.prepared:
            raise AssertionError("missing observer")
        self.snapshot = {k: self.version(k) for k in self.rows}
        complete = {k: v.endswith(b"\n") for k, v in self.snapshot.items()}
        stalled = next((k for k, v in self.snapshot.items() if not v.endswith(b"11\n")), None)
        return stalled is None, stalled, complete

    def sleep(self, seconds):
        self.now += round(seconds * 1e9)

    def invoke(self, **overrides):
        kwargs = dict(ready=lambda: True, current=lambda: self.valid, stop=lambda: self.stopped,
                      revoked=lambda: self.revoked, clock=lambda: self.now, select_fn=self.select,
                      read_fn=self.read, sleep_fn=self.sleep)
        return self.edge.run_edge(self.window, self, self.inspect, lambda: self.snapshot,
                                  self.version, int, **(kwargs | overrides))


@unittest.skipUnless(REPO, "set WINDOW238_EDGE345 to the repository containing the pinned commit")
class Replay(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.gate = load("wake_gate324", "01e8557fa4cada4aba694ec516357734ea0f60bf644b29455dc07580f1e2ed80")
        with patch.dict(sys.modules, wake_gate324=cls.gate):
            cls.edge = load("edge345", "58be3766aaba066bdd7d3e5ff1c90c09ed828e3bc683cb441aaaebe2ae415c01")

    def streams(self, stalled=(0,)):
        s = Streams(self.gate, stalled)
        s.edge = self.edge
        return s

    def test_same_append_fixed_poll_and_events(self):
        s = self.streams()
        s.publish(0, 0, b"")
        s.publish(0, MS, b"11\n")
        self.assertEqual(s.invoke()["status"], "ready")
        self.assertEqual((s.now, len(s.reads), len(s.notifications)), (MS, 10, 2))
        poll = self.streams()
        poll.prepare()
        self.assertEqual(poll.inspect()[1], 0)
        poll.sleep(.001)
        poll.rows[0] += b"11\n"
        self.assertNotEqual(poll.version(0), poll.snapshot[0])
        self.assertTrue(poll.inspect()[0])
        self.assertEqual((poll.now, len(poll.reads), poll.notifications), (MS, 9, []))
        self.assertEqual(s.rows, poll.rows)
        self.assertEqual(s.reads[:4] + s.reads[5:], poll.reads)
        self.assertEqual(s.ack, [b"next"])

    def test_four_distinct_stalls_and_partial_tail(self):
        for partial in (True, False):
            with self.subTest(partial=partial):
                s = self.streams(range(4))
                for k in range(4):
                    s.publish(k, (k+1)*MS, b"11" if partial and k == 3 else b"11\n")
                if partial:
                    s.publish(3, 4*MS+1, b"\n")
                result = s.invoke()
                self.assertEqual((result["inspections"], result["probes"], len(s.reads)), (5, 4, 24))
                self.assertEqual(s.notifications, [20, 21, 22, 23])
                self.assertEqual((result["status"], s.now), ("fallback", 5*MS) if partial else ("ready", 4*MS))
                self.assertEqual(len(s.frames), int(partial))
                self.assertEqual(s.invoke()["status"], "spent")
                self.assertEqual((len(s.reads), len(s.notifications), s.ack), (24, 4, [b"next"]))

    def test_identical_counts_different_bytes(self):
        totals = []
        for cut in (1, 2):
            s = self.streams()
            before = list(map(len, s.rows.values()))
            line = b"11\n"
            s.publish(0, MS, line[:cut])
            s.publish(0, 2*MS, line[cut:])
            result = s.invoke()
            self.assertEqual((result["status"], result["inspections"], result["probes"]), ("ready", 3, 2))
            self.assertEqual((s.selected, len(s.reads)), ([20, 20], 14))
            after = list(map(len, s.rows.values()))
            self.assertEqual((before, after), ([3, 6, 6, 6], [6, 6, 6, 6]))
            totals.append(sum(size for _, size in s.reads))
        self.assertEqual(totals, [77, 79])

    def test_revocation_during_select(self):
        s = self.streams()
        s.publish(0, MS, b"11\n")

        def revoke(*args):
            s.revoked = True
            return s.select(*args)

        result = s.invoke(select_fn=revoke)
        self.assertEqual((result["status"], result["events"], result["probes"]), ("revoked", 0, 0))
        self.assertEqual((s.notifications, s.ack), ([20], [b"next"]))

    def test_source_loss_is_a_read_but_no_reconciliation(self):
        s = self.streams()
        s.publish(0, MS, b"", self.gate.IN_IGNORED)
        result = s.invoke()
        self.assertEqual((result["status"], result["events"], s.now), ("fallback", 0, 5*MS))
        self.assertEqual((s.notifications, len(s.reads), s.ack), ([20], 4, [b"next"]))

    def test_current_changes_inside_inspect(self):
        s = self.streams(())
        inspect = s.inspect

        def invalidate():
            s.valid = False
            return inspect()

        s.inspect = invalidate
        self.assertEqual(s.invoke()["status"], "ready")
        self.assertFalse(s.valid)  # Caller must reject this result.

    def test_stop_during_claim(self):
        s = self.streams()
        claim = s.claim

        def stop(key):
            s.stopped = True
            return claim(key)

        s.claim = stop
        self.assertEqual(s.invoke()["status"], "stop")
        self.assertEqual((s.selected, s.notifications, s.now), ([20], [], 5*MS))

    def test_reentry_error_replaces_prior_result(self):
        s = self.streams(())
        self.assertEqual(s.invoke()["status"], "ready")

        def broken_stop():
            raise OSError("unavailable")

        with self.assertRaises(OSError):
            s.invoke(stop=broken_stop)
        self.assertEqual(s.window._result, ("callback-error", "OSError"))
        self.assertEqual((s.invoke()["status"], s.now, len(s.reads)), ("spent", 0, 4))
