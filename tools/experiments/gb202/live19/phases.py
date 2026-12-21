"""One LIVE19 window, one request. No IO other than the supplied read3.

Use one instance and one lock for all readers. Take the baseline before
publishing the lease. Call step(lease=(start_ns, end_ns)) on first closure,
then step() regularly until the gate reaches idle and throughout the trial.
Call step("headers") before sending headers and step("body", True) only
after complete 100 and verified HOLD (or verified solo conditions), before
sending the body. Deliver the verified client report exactly once after
EOF and exit. A finishing phase needs only passive samples until delivered.
Call step("settled", True) after independent delivery/accounting/idle checks.
Hold lock across removal of your own marker and step("opened"), then stop
sampling. A failed trace grants no retry. Recovery is always independent.
"""

from copy import deepcopy
from threading import RLock

from control_witness import ControlWitness, delivered
from gateway_witness3 import Barrier, check, require

LIMIT_NS = 50_000_000


class Phases:
    def __init__(self, pid, generation, read3, *, reconciled=None, before=None):
        """For historical unknown counts supply the exact reconciled read3 triple
        as before, and the matching (pid, generation, at, unknown) as reconciled.
        """
        self.lock = RLock()
        self._read = read3
        self._pid, self._generation = pid, generation
        row, begin, end = read3(pid, generation) if before is None else before
        self._drain = Barrier(pid, generation, row, begin, end, reconciled=reconciled)
        require(end - begin < LIMIT_NS)
        self._last, self.end = dict(row), end
        self.phase = "open"
        self._report = None
        self.samples, self.max_gap_ns = 1, 0
        self.max_read_ns = end - begin

    @property
    def last(self):
        with self.lock:
            return deepcopy(self._last)

    def step(self, event=None, proof=None, *, lease=None):
        """Take exactly one sample, return phase, latch failure on every error."""
        with self.lock:
            phase = self.phase
            require(phase not in ("failed", "opened"))
            self.phase = "failed"
            row, begin, end = self._read(self._pid, self._generation)
            check(row, self._pid, self._generation, begin, end)
            gap = row["at"] - self._last["at"]
            require(self.end < begin and end - begin < LIMIT_NS and 0 < gap < LIMIT_NS)
            require(event in ("body", "delivered", "settled") or proof is None)
            require(phase == "open" or lease is None)
            if phase in ("open", "draining"):
                require(event is None)
                if phase == "open":
                    require(type(lease) is tuple and len(lease) == 2)
                    require(all(type(v) is int and v > 0 for v in lease))
                    require(0 < lease[1] - lease[0] <= 125_000_000_000)
                    self._lease = lease
                new = "draining"
                if self._drain.observe(row, begin, end, self._lease):
                    self._control = ControlWitness(self._pid, self._generation,
                                                   self._lease, row, begin, end)
                    new = "idle"
            elif event == "opened":
                # Once open, new public work may already have arrived.
                require(phase == "settled" and row["interval"] is None)
                require(row["revision"] == self._last["revision"] + 1)
                require(row["pending"] == 0 and row["unknown"] == self._last["unknown"])
                require(all(row[k] >= self._last[k] for k in ("admitted", "completed", "refused")))
                new = "opened"
            else:
                if phase == "finishing":
                    require(event is None)
                if event == "delivered":
                    require(phase == "body")
                    delivered(proof)
                    self._report = dict(proof)
                if self._report is not None:
                    # Gateway may finish before EOF or shortly after client exit.
                    if row["completed"] == self._control.completed:
                        event, proof = None, None
                    else:
                        event, proof = "delivered", self._report
                new = self._control.observe(row, begin, end, event=event, proof=proof)
                if new == "delivered":
                    self._report = None
                elif self._report is not None:
                    new = "finishing"
            self._last, self.end = deepcopy(row), end
            self.max_gap_ns = max(self.max_gap_ns, gap)
            self.max_read_ns = max(self.max_read_ns, end - begin)
            self.samples += 1
            self.phase = new
            return new
