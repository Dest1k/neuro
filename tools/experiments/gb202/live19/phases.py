"""One LIVE19 window, one request. No IO other than the supplied read3.

Use one instance and one lock for all readers. Pass the last authenticated
open read3 triple as prepared. Construct immediately before publishing the
lease and retain the cutoff sample. Call step(lease=(start_ns, end_ns)) on
first closure, then step() regularly until idle and throughout the trial.
Verify isolation, engine idle and delivery independently while sampling.
Bind that evidence to the start of continuous idle (isolated) and call
step("headers", (pid, generation, at, unknown)) before sending headers.
Call step("body", True) after complete 100 and verified HOLD (or verified
solo conditions), before
sending the body. Deliver the verified client report exactly once after
EOF and exit. A finishing phase needs only passive samples until delivered.
Call step("settled", True) after independent delivery/accounting/idle checks.
Hold lock across removal of your own marker and step("opened"), then stop
sampling. A failed trace grants no retry. Recovery is always independent.
"""

from copy import deepcopy
from re import fullmatch
from threading import RLock

from control_witness import ControlWitness, delivered
from gateway_witness3 import Barrier, check, require

LIMIT_NS = 50_000_000


def validate_open(row, begin, end, pid, generation, *, floor, reconciled=None):
    """Match one fresh open read to a pinned baseline in this generation.

    The caller separately verifies the origin of floor and any historical
    reconciliation. Public work can advance before the lease. Its active and
    pending counts must still drain before the first controlled header.
    """
    require(type(pid) is int and pid > 1)
    require(type(generation) is str and fullmatch("[a-f0-9]{32}", generation))
    require(type(floor) is dict and floor.get("open") is True and floor.get("interval") is None)
    if "pid" in floor:
        require(type(floor["pid"]) is int and floor["pid"] == pid)
    if "generation" in floor:
        require(type(floor["generation"]) is str and floor["generation"] == generation)
    counters = ("admitted", "completed", "refused")
    for key in counters + ("active", "pending", "at", "revision", "unknown"):
        require(type(floor.get(key)) is int and floor[key] >= 0)
    require(floor["admitted"] == floor["active"] + floor["completed"] + floor["unknown"])
    if floor["unknown"] or reconciled is not None:
        require(type(reconciled) is tuple and len(reconciled) == 4)
        require(type(reconciled[1]) is str and all(type(reconciled[i]) is int for i in (0, 2, 3)))
        require(reconciled == (pid, generation, floor["at"], floor["unknown"]))
    require(type(row) is dict and type(row.get("generation")) is str)
    row = dict(row)
    check(row, pid, generation, begin, end)
    require(0 < floor["at"] < begin and end - begin < LIMIT_NS)
    require(row["interval"] is None and row["revision"] == floor["revision"])
    require(row["unknown"] == floor["unknown"])
    require(all(row[k] >= floor[k] for k in counters))
    return row


class Phases:
    @classmethod
    def from_floor(cls, pid, generation, read3, *, floor, reconciled=None):
        """Start from one live read. Never infer a historical proof from it.

        For nonzero unknown, reconciled must be an independently verified
        (pid, generation, floor_at, floor_unknown) from the pinned baseline.
        """
        row, begin, end = read3(pid, generation)
        row = validate_open(row, begin, end, pid, generation,
                            floor=floor, reconciled=reconciled)
        # Bind the unchanged cumulative count to this exact sample for Barrier.
        proof = (pid, generation, row["at"], row["unknown"]) if reconciled is not None else None
        return cls(pid, generation, read3, before=(row, begin, end), reconciled=proof)

    def __init__(self, pid, generation, read3, *, prepared=None, reconciled=None, before=None):
        """CUTOVER5 takes a fresh edge even when the last open read was busy.

        For pre-bound observations use before and reconciled as in from_floor.
        Those callers cannot import changes to their pinned count.
        """
        self.lock = RLock()
        self._read = read3
        self._pid, self._generation = pid, generation
        if prepared is not None:
            require(before is None and reconciled is None)
            prepared = deepcopy(prepared)
        row, begin, end = read3(pid, generation) if before is None else before
        self._drain = Barrier(pid, generation, row, begin, end, reconciled=reconciled,
                              prepared=prepared)
        self._cutover = prepared is not None
        if prepared is not None:
            require(prepared[2] - prepared[1] < LIMIT_NS)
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

    @property
    def cutoff(self):
        """The last open observation, including outstanding work and history."""
        return dict(self._drain.base)

    @property
    def isolated(self):
        """The closed sample that ended drain. Passive reads must preserve it."""
        with self.lock:
            require(self.phase == "idle")
            return deepcopy(self._drain.last)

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
            if self._cutover and event == "headers":
                # Bind independent evidence only after drain. This step's
                # fresh read must still agree with the sealed control totals.
                require(phase == "idle" and type(proof) is tuple and len(proof) == 4)
                require(all(type(proof[i]) is int for i in (0, 2, 3)))
                idle = self._drain.last
                require(proof == (self._pid, self._generation, idle["at"], idle["unknown"]))
                proof = None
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
                if not self._cutover:
                    require(row["pending"] == 0 and row["unknown"] == self._last["unknown"])
                else:
                    # settled already proved delivery with zero active/pending.
                    # New public work can complete before this first open read.
                    require(row["unknown"] >= self._last["unknown"])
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
