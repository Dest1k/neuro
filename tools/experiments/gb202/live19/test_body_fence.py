"""Offline LIVE19 GPU0 model. No permission channel, device or actual write."""
from pathlib import Path
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

here = Path(__file__).resolve().parent
sys.path[:0] = [str(here), str(here.parents[2])]


def offline(event, args):
    if event.startswith("socket.") or event in ("subprocess.Popen", "os.system", "ctypes.dlopen"):
        raise RuntimeError("offline only")


if __name__ == "__main__":
    sys.addaudithook(offline)

import gpu0_bridge as bridge


class Fence:
    """One consumer. Retain the original HOLD through both simulated handoffs."""
    def __init__(self, confirmation):
        self.confirmation = confirmation
        self.used = False

    def simulate(self, check, stamp, handoff, output):
        if self.used:
            raise RuntimeError("spent")
        self.used = True
        if check() is not True:
            return
        a, b = stamp()
        if not self.confirmation.current(a, b):
            return
        handoff()
        if check() is not True:
            return
        c, d = stamp()
        if c >= a and d >= b and self.confirmation.current(c, d):
            output.extend(b"fixture")


class BodyFence(unittest.TestCase):
    def setUp(self):
        self.frames = []
        self.gate = SimpleNamespace(failed=False)
        self.output = bytearray()
        self.expiry = 100 + bridge._NIF1_TTL_NS
        self.perf, self.boot = 120, 10_120
        self.confirm()

    def confirm(self, until=2_000_000_000, *, skip_check=False):

        def hold(gate, observer, frames, outputs, generations, **kwargs):
            frames.append(dict(start_ns=100, sequences={"0": 3}, duty=[0], epoch=1))
            if not skip_check:
                self.assertIs(kwargs["check"](), True)
            return SimpleNamespace(epoch=1), {"0": {}}

        actor = bridge.After100(hold, self.gate, None, self.frames, {"0": None},
                                {"0": "fixture"}, lambda: True)
        with patch.object(bridge, "boot", side_effect=[10_095, 10_110]), \
             patch.object(bridge, "time", perf_counter_ns=Mock(side_effect=[94, 96, 109])):
            self.assertIs(actor(10_090, until), True)
        self.actor = actor

    def run_once(self, handoff=lambda: None, *, check=lambda: True, expected=b""):
        args = check, lambda: (self.perf, self.boot), handoff, self.output
        fence = Fence(self.actor)
        fence.simulate(*args)
        with self.assertRaisesRegex(RuntimeError, "spent"):
            fence.simulate(*args)
        self.assertEqual(self.output, expected)
        self.assertTrue(all(f["duty"] == [0] for f in self.frames))

    def delay(self, ns):
        self.perf += ns
        self.boot += ns

    def test_missing_operator_check_cannot_release_body(self):
        with self.assertRaisesRegex(RuntimeError, "unverified HOLD"):
            self.confirm(skip_check=True)

    def test_before_expiry(self):
        self.run_once(lambda: self.delay(self.expiry - self.perf - 1), expected=b"fixture")

    def test_expired_on_receipt(self):
        self.run_once(lambda: self.delay(self.expiry - self.perf))

    def test_expired_before_permission(self):
        self.delay(self.expiry - self.perf)
        self.run_once(lambda: self.fail("issued stale permission"))

    def test_replacement_before_consumer(self):
        self.frames[-1] = dict(self.frames[-1], start_ns=105, sequences={"0": 4})
        self.run_once(lambda: self.fail("issued for replacement"))

    def test_equal_copy_before_consumer(self):
        self.frames[-1] = dict(self.frames[-1])
        self.run_once(lambda: self.fail("lost original frame"))

    def test_mutation_before_consumer(self):
        self.frames[-1]["sequences"]["0"] += 1
        self.run_once(lambda: self.fail("issued for changed sequence"))

    def test_original_shorter_budget(self):
        # BOOTTIME still has one ns in reserve. The conservative perf
        # deadline from the initial clock bracket has already expired.
        self.confirm(until=50_010_121)
        self.run_once(lambda: self.fail("renewed operator deadline"))

    def test_revoked_on_receipt(self):
        self.run_once(check=iter([True, False]).__next__)

    def test_revoked_gate(self):
        self.run_once(lambda: setattr(self.gate, "failed", True))

    def test_suspend(self):
        self.run_once(lambda: setattr(self, "boot", self.boot + 5_000_000))

    def test_later_frame(self):
        self.run_once(lambda: self.frames.append(dict(self.frames[-1], start_ns=122)))

    def test_in_place_change(self):
        self.run_once(lambda: self.frames[-1]["sequences"].update({"0": 4}))


if __name__ == "__main__":
    unittest.main()
