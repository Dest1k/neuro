"""Offline bridge for the second window. Does not launch, grant or resume."""
from copy import deepcopy
import time

from bench_resident_loopback import _NIF1_TTL_NS


def boot():
    return time.clock_gettime_ns(time.CLOCK_BOOTTIME)


class After100:
    """Supply as confirm(t100, until) to body_exchange in a separately sealed GPU0 build."""
    def __init__(self, hold_for_body, gate, observer, frames, outputs, generations, check):
        if list(outputs) != ["0"] or list(generations) != ["0"]:
            raise ValueError("only GPU0")
        self.used = False
        self.ticket = None
        self.reads = None
        self.trace = {}
        self.hold = hold_for_body
        self.args = gate, observer, frames, outputs, generations
        self.check = check
        self._confirmed = None

    def __call__(self, t100, until):
        if self.used:
            raise RuntimeError("already spent")
        self.used = True
        lo = time.perf_counter_ns()
        stamp = boot()
        hi = time.perf_counter_ns()
        # Pair the two clock domains conservatively. Never subtract cross-clock readings.
        deadline = lo + (until - stamp) - 50_000_000
        if not (0 < t100 <= stamp < until <= t100 + 3_000_000_000
                and 0 <= hi - lo < 1_000_000 and hi < deadline):
            raise TimeoutError("clock bracket")
        self.trace.update(continue_boot_ns=t100, boot_ns=stamp, lo_perf_ns=lo, hi_perf_ns=hi)
        gate, _, frames, _, _ = self.args
        before = len(frames)
        verified = False

        def verify():
            nonlocal verified
            verified = self.check() is True
            return verified

        self.ticket, self.reads = self.hold(*self.args, deadline_ns=deadline, check=verify)
        if not verified or self.ticket is None or list(self.reads) != ["0"] or len(frames) != before + 1:
            raise RuntimeError("unverified HOLD")
        # hold_for_body already checked the operator after the ACK and
        # revalidated this frame. Keep its original expiry until the body write.
        frame = frames[-1]
        original = deepcopy(frame)
        expiry = min(deadline, frame["start_ns"] + _NIF1_TTL_NS)
        after = time.perf_counter_ns()
        end = boot()
        if (gate.failed or len(frames) != before + 1 or frames[-1] is not frame
                or frame != original or frame["epoch"] != self.ticket.epoch
                or frame["duty"] != [0] or frame["start_ns"] > after
                or not hi <= after < expiry or not stamp <= end < until - 50_000_000
                or abs((end - stamp) - (after - hi)) > 2_000_000):
            raise RuntimeError("unverified HOLD")
        # Pin the frame here. Looking up the latest one after returning to
        # the caller can silently renew a different command during handoff.
        self._confirmed = (before + 1, frame, original, after, end, expiry, until - 50_000_000)
        self.trace.update(confirmed_boot_ns=end, confirmed_perf_ns=after)
        return True

    def current(self, perf_ns, boot_ns):
        """Check the same HOLD after a fresh operator check, before writing."""
        if self._confirmed is None:
            return False
        count, frame, original, perf, stamp, expiry, cutoff = self._confirmed
        gate, _, frames, _, _ = self.args
        return (not gate.failed and len(frames) == count and frames[-1] is frame
                and frame == original and frame["epoch"] == self.ticket.epoch
                and perf <= perf_ns < expiry and stamp <= boot_ns < cutoff
                and abs((boot_ns - stamp) - (perf_ns - perf)) <= 2_000_000)
