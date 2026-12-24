"""One LIVE19 window, one request or an explicit cohort plan. No IO other than read3.

Use one instance and one lock for all readers. Pass the last authenticated
open read3 triple as prepared. Construct immediately before publishing the
lease and retain the cutoff sample. Call step(lease=(start_ns, end_ns)) on
first closure, then step() regularly until idle and throughout the trial.
Verify isolation, engine idle and delivery independently while sampling.
Bind that evidence to the start of continuous idle (isolated) and call
step("headers", (pid, generation, at, unknown)) before sending headers.
Call step("body", True) after complete 100 and verified HOLD (or verified
solo conditions), before sending the body. With a cohort, pass
{"rid": rid, "hold": True} per bound client. Deliver each verified report
exactly once after EOF and exit. A cohort in finishing may still have more
bodies and client reports. Sample until the gateway also confirms completion.
Call step("settled", True) after independent delivery/accounting/idle checks.
Hold lock across removal of your own marker and step("opened"), then stop
sampling. A failed trace grants no retry. Recovery is always independent.
"""

from copy import copy, deepcopy
from re import fullmatch
from threading import RLock

from control_witness import CohortPlan, CohortWitness, ControlWitness
from gateway_witness3 import Barrier, check, require
from window_budget import ARCHIVE, ArmedWindow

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


def recovery_observation(read, clock, sleep, until):
    """Retry only the read-only status endpoint after reopening.

    Keep the reader's original per-sample deadline. No health request,
    release or other action is executed by this function.
    """
    while until - clock() >= LIMIT_NS:
        try:
            sample = read()
        except TimeoutError:
            if until - clock() <= LIMIT_NS:
                raise
            sleep(.01)
            continue
        row, begin, end = sample
        require(0 < begin <= row["at"] <= end < begin + LIMIT_NS)
        if end < until and clock() < until:
            return sample
        break
    raise TimeoutError("gateway recovery observation")


class Phases:
    @classmethod
    def from_floor(cls, pid, generation, read3, *, window, floor, reconciled=None,
                   cohort_plan=None):
        """Start from one live read; cohort_plan selects CohortWitness, default stays single-client.

        For nonzero unknown, reconciled must be an independently verified
        (pid, generation, floor_at, floor_unknown) from the pinned baseline.
        """
        row, begin, end = read3(pid, generation)
        row = validate_open(row, begin, end, pid, generation,
                            floor=floor, reconciled=reconciled)
        # Bind the unchanged cumulative count to this exact sample for Barrier.
        proof = (pid, generation, row["at"], row["unknown"]) if reconciled is not None else None
        return cls(pid, generation, read3, window=window, before=(row, begin, end), reconciled=proof,
                   cohort_plan=cohort_plan)

    def __init__(self, pid, generation, read3, *, window, prepared=None, reconciled=None,
                 before=None, cohort_plan=None):
        """CUTOVER5 takes a fresh edge even when the last open read was busy.

        For pre-bound observations use before and reconciled as in from_floor.
        Those callers cannot import changes to their pinned count.
        """
        self.lock = RLock()
        require(window is ARCHIVE or (type(window) is ArmedWindow and window.previous is None))
        self._window = window
        self._extensions = []
        self._read = read3
        self._pid, self._generation = pid, generation
        self._cohort_plan = None if cohort_plan is None else CohortPlan(cohort_plan)
        if prepared is not None:
            require(before is None and reconciled is None)
            prepared = deepcopy(prepared)
        row, begin, end = read3(pid, generation) if before is None else before
        if window is ARCHIVE:
            self._drain = Barrier.archived(pid, generation, row, begin, end,
                                           reconciled=reconciled, prepared=prepared)
        else:
            self._drain = Barrier(pid, generation, row, begin, end, reconciled=reconciled,
                                  prepared=prepared, max_lease_ns=window.plan.max_lease_ns)
        self._cutover = prepared is not None
        if prepared is not None:
            require(prepared[2] - prepared[1] < LIMIT_NS)
        require(end - begin < LIMIT_NS)
        self._last, self.end = dict(row), end
        self.phase = "open"
        self.samples, self.max_gap_ns = 1, 0
        self.max_drain_gap_ns = self.max_strict_gap_ns = self.drain_timeouts = 0
        self.max_read_ns = end - begin

    @property
    def window(self):
        with self.lock:
            return self._window

    @property
    def extensions(self):
        """Observation evidence only. Keep the separately verified timer chain."""
        with self.lock:
            return deepcopy(self._extensions)

    def _control_for(self, plan, lease, row, begin, end):
        args = self._pid, self._generation, lease, row, begin, end
        if self._cohort_plan is None:
            return ControlWitness(*args, max_lease_ns=plan.max_lease_ns)
        return CohortWitness(*args, max_lease_ns=plan.max_lease_ns, plan=self._cohort_plan)

    def extend(self, new_plan, *, operation, generation, requested_due_ns,
               timer_due_ns, confirmed_ns, independent, clock):
        """Check a changed independent timer and gateway before retiring the old plan.

        The operator keeps the old recovery armed until successful confirmation.
        No issued client binding can migrate to a new gateway revision.
        """
        with self.lock:
            phase, old = self.phase, self._window
            self.phase = "failed"
            require(old is not ARCHIVE and phase in ("draining", "idle"))
            updated = old.extend(new_plan, operation=operation, generation=generation,
                                 requested_due_ns=requested_due_ns, timer_due_ns=timer_due_ns,
                                 confirmed_ns=confirmed_ns, independent=independent)
            cutoff = (old.plan.start_ns + old.plan.drain_ns if phase == "draining"
                      else old.timer_due_ns)
            now = clock()
            require(type(now) is int and self.end <= confirmed_ns <= now < cutoff)
            row, begin, end = self._read(self._pid, self._generation)
            require(now <= begin and end - begin < LIMIT_NS)
            gap = row["at"] - self._last["at"]
            require(0 < gap < LIMIT_NS and row["refused"] >= self._last["refused"])
            candidate = copy(self._drain)
            idle = candidate.extend(row, begin, end, lease=new_plan.lease,
                                    max_lease_ns=new_plan.max_lease_ns, idle=phase == "idle")
            if idle:
                control = self._control_for(new_plan, new_plan.lease, row, begin, end)
            confirmed = clock()
            require(type(confirmed) is int and end <= confirmed < cutoff
                    and confirmed - row["at"] < LIMIT_NS)
            self._extensions.append(dict(phase=phase, previous=deepcopy(self._last),
                                         row=deepcopy(row), begin_ns=begin, end_ns=end,
                                         verified_ns=confirmed))
            self._last, self.end = deepcopy(row), end
            self._drain, self._lease, self._window = candidate, new_plan.lease, updated
            self.max_gap_ns = max(self.max_gap_ns, gap)
            self.max_strict_gap_ns = max(self.max_strict_gap_ns, gap)
            self.max_read_ns = max(self.max_read_ns, end - begin)
            self.samples += 1
            if idle:
                self._control = control
            self.phase = "idle" if idle else "draining"
            return updated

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

    def step(self, event=None, proof=None, *, lease=None, drain_clock=None):
        """Only a passive timeout during a bounded drain can leave the phase pending."""
        with self.lock:
            phase = self.phase
            require(phase not in ("failed", "opened"))
            self.phase = "failed"
            draining = drain_clock is not None
            window = self._window
            plan = ARCHIVE if window is ARCHIVE else window.plan
            if draining:
                require(phase == "draining" and event is proof is lease is None)
                limit = min(self._lease[0] + plan.drain_ns, self._lease[1])
                require(drain_clock() < limit)
            try:
                row, begin, end = self._read(self._pid, self._generation)
            except TimeoutError:
                if not draining or drain_clock() >= limit:
                    raise
                # No sample, transition, credit or renewed deadline.
                self.drain_timeouts += 1
                self.phase = "draining"
                return self.phase
            if draining:
                require(end < limit and drain_clock() < limit)
            if window is not ARCHIVE:
                require(end < window.timer_due_ns)
                if phase in ("open", "draining"):
                    require(end < plan.start_ns + plan.drain_ns)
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
                    require(0 < lease[1] - lease[0] <= plan.max_lease_ns)
                    require(window is ARCHIVE or lease == plan.lease)
                    self._lease = lease
                new = "draining"
                # After a long gap, require another fresh sample before going idle.
                idle = self._drain.observe(row, begin, end, self._lease)
                if idle and row["at"] - self._last["at"] < LIMIT_NS:
                    self._control = self._control_for(plan, self._lease, row, begin, end)
                    new = "idle"
            elif event == "opened":
                # Only this sample is outside Barrier and ControlWitness.
                check(row, self._pid, self._generation, begin, end)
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
                new = self._control.observe(row, begin, end, event=event, proof=proof)
            gap = row["at"] - self._last["at"]
            require(self.end < begin and end - begin < LIMIT_NS and gap > 0)
            if draining:
                self.max_drain_gap_ns = max(self.max_drain_gap_ns, gap)
            else:
                require(gap < LIMIT_NS)
                self.max_strict_gap_ns = max(self.max_strict_gap_ns, gap)
            self._last, self.end = deepcopy(row), end
            self.max_gap_ns = max(self.max_gap_ns, gap)
            self.max_read_ns = max(self.max_read_ns, end - begin)
            self.samples += 1
            self.phase = new
            return new
