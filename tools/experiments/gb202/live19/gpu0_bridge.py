"""Confirm one HOLD for an explicit fleet before body transfer. No launch or resume."""
from copy import deepcopy
import time

from bench_resident_loopback import _NIF1_TTL_NS


def boot():
    return time.clock_gettime_ns(time.CLOCK_BOOTTIME)


class After100:
    """Supply as confirm(t100, until) to body_exchange in a sealed build.

    Ranks come from the plan, never the number of workers that answered.
    Output and generation order match the duty vector. ACKs can arrive out of order.
    """
    def __init__(self, hold_for_body, gate, observer, frames, outputs, generations, check,
                 *, ranks=("0",)):
        if type(ranks) is not tuple or ranks not in (
                ("0",), ("0", "1"), ("0", "1", "2", "3")):
            raise ValueError("unsupported ranks")
        self.ranks = ranks
        self._keys = frozenset(ranks)
        self.used = False
        self.ticket = None
        self.reads = None
        self.trace = {}
        self.hold = hold_for_body
        self.args = gate, observer, frames, outputs, generations
        self.check = check
        self._confirmed = None
        if (tuple(outputs) != ranks or tuple(generations) != ranks
                or len(set(generations.values())) != len(ranks)):
            raise ValueError("outputs and unique generations must match ranks in order")
        self._bindings = tuple(outputs.items()), tuple(generations.items())

    def _maps_ok(self):
        _, _, _, outputs, generations = self.args
        return self._bindings == (tuple(outputs.items()), tuple(generations.items()))

    def _has_rank_keys(self, mapping):
        return isinstance(mapping, dict) and mapping.keys() == self._keys

    def __call__(self, t100, until):
        if self.used:
            raise RuntimeError("already spent")
        self.used = True
        try:
            return self._confirm(t100, until)
        except BaseException:
            # A failed second bridge must also invalidate the first ticket.
            invalidate = getattr(self.hold, "invalidate", None)
            if invalidate is not None:
                invalidate()
            raise

    def _confirm(self, t100, until):
        if not self._maps_ok():
            raise ValueError("rank mappings changed before publication")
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
        if not verified or self.ticket is None or len(frames) != before + 1:
            raise RuntimeError("unverified HOLD")
        # hold_for_body already checked the operator after the ACK and
        # revalidated this frame. Keep its original expiry until the body write.
        frame = frames[-1]
        original = deepcopy(frame)
        reads = deepcopy(self.reads)
        expiry = min(deadline, frame["start_ns"] + _NIF1_TTL_NS)
        after = time.perf_counter_ns()
        end = boot()
        if (gate.failed or len(frames) != before + 1 or frames[-1] is not frame
                or frame != original or frame["epoch"] != self.ticket.epoch
                or frame.get("duty") != [0] * len(self.ranks)
                or not self._has_rank_keys(frame.get("sequences"))
                or self.reads != reads or not self._has_rank_keys(self.reads)
                or not self._maps_ok()
                or frame["start_ns"] > after
                or not hi <= after < expiry or not stamp <= end < until - 50_000_000
                or abs((end - stamp) - (after - hi)) > 2_000_000):
            raise RuntimeError("unverified HOLD")
        # Pin the frame here. Looking up the latest one after returning to
        # the caller can silently renew a different command during handoff.
        self._confirmed = (before + 1, frame, original, reads, after, end, expiry, until - 50_000_000)
        self.trace.update(confirmed_boot_ns=end, confirmed_perf_ns=after)
        return True

    def current(self, perf_ns, boot_ns):
        """Check the same HOLD after a fresh operator check, before writing."""
        if self._confirmed is None:
            return False
        count, frame, original, reads, perf, stamp, expiry, cutoff = self._confirmed
        gate, _, frames, _, _ = self.args
        return (not gate.failed and len(frames) == count and frames[-1] is frame
                and frame == original and frame["epoch"] == self.ticket.epoch
                and self._maps_ok() and self.reads == reads
                and perf <= perf_ns < expiry and stamp <= boot_ns < cutoff
                and abs((boot_ns - stamp) - (perf_ns - perf)) <= 2_000_000)
