"""Offline bridge for the second window. Does not launch, grant or resume."""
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
        self.ticket, self.reads = self.hold(*self.args, deadline_ns=deadline, check=self.check)
        if self.ticket is None or list(self.reads) != ["0"] or len(frames) != before + 1:
            raise RuntimeError("unverified HOLD")
        # The final check can block. Keep the original frame's expiry even
        # if a newer frame is published while the operator checks the gate.
        frame = frames[-1]
        expiry = min(deadline, frame["start_ns"] + _NIF1_TTL_NS)
        if self.check() is not True:
            raise RuntimeError("unverified HOLD")
        after = time.perf_counter_ns()
        end = boot()
        if (gate.failed or len(frames) != before + 1 or frames[-1] is not frame
                or not hi <= after < expiry or not stamp <= end < until - 50_000_000
                or abs((end - stamp) - (after - hi)) > 2_000_000):
            raise RuntimeError("unverified HOLD")
        self.trace.update(confirmed_boot_ns=end, confirmed_perf_ns=after)
        return True
