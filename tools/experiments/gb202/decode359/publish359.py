# SPDX-License-Identifier: MIT
"""Isolated single-use adapter, without a launcher, timer or source of authority.

The sole ingress owner binds four distinct ordered InferencePipe instances to
authenticated worker generations and one reserved operation. It verifies all
NDRAIN2 ACKs, supplies original NPREP1 lines and ordered Warm records from
those workers on the same monotonic ns clock, and excludes concurrent writers
including heartbeats. One chain per selected rank starts at the NPREP1 sequence.
armed(operation, until_ns) must check the live mandate, cohort, protections and
an independent bound on *completion*, including loss of this publisher. The
worker's entry TTL alone is insufficient. The owner calls revoke immediately
on ingress, loss, stop or cutoff and verifies drain and recovery separately.
Callbacks must be nonblocking and non-reentrant. No replay after restart.
"""
from dataclasses import dataclass
import re
from threading import Event, Lock

if __package__:
    from .probe359 import Probe, Proposal
else:
    from probe359 import Probe, Proposal


_PREP = re.compile(rb"NPREP1 ([1-9][0-9]{0,18}) ([1-9][0-9]{0,18}) ([0-9a-f]{32})\n")
_DRAIN = re.compile(rb"NDRAIN2 ([1-9][0-9]{0,18}) ([1-9][0-9]{0,18}) 0 0 0 "
                    rb"([1-9][0-9]{0,18}) 0 ([0-9a-f]{32})\n")
_HOLD = Proposal((0, 0, 0, 0), 0, "revoked")


@dataclass(frozen=True)
class Warm:
    """Verified command receipt and original ACK. expires_ns is a conservative
    lower bound on worker expiry, accounting for tick truncation and skew."""
    sequence: int
    sent_ns: int
    expires_ns: int
    duty: int
    release: bool
    ack: bytes


@dataclass(frozen=True)
class _Decision:
    permille: int
    release: bool
    reason: str = "decode359"


@dataclass(frozen=True)
class Write:
    rank: int
    duty: int
    release: bool
    begin_ns: int | None
    end_ns: int | None
    sequence: int | None  # None means unknown outcome, never retry.


class Publisher:
    def __init__(self, plan, writers, generations, *, clock, armed, close_all):
        self._probe = Probe(plan)
        if not (type(writers) is tuple and len(writers) == len(set(map(id, writers))) == 4
                and type(generations) is tuple and len(generations) == 4
                and all(type(g) is str and re.fullmatch("[0-9a-f]{32}", g) for g in generations)
                and len(set(generations)) == 4 and all(map(callable, (clock, armed, close_all)))):
            raise ValueError("invalid rank bindings or callbacks")
        self._plan, self._writers, self._generations = plan, writers, generations
        self._clock, self._armed, self._close_all = clock, armed, close_all
        self._lock, self._stop = Lock(), Event()
        self._used = self._held = False
        self._last = 0
        self._writes = []

    @property
    def writes(self):
        with self._lock:
            return tuple(self._writes)

    def _time(self):
        try:
            now = self._clock()
            if type(now) is int and now >= self._last and now > 0:
                self._last = now
                return now
        except Exception:
            pass
        return None

    def _ready(self, lines, warm, now, until):
        plan = self._plan
        if (type(lines) is not tuple or type(warm) is not tuple
                or len(lines) != plan.width or len(warm) != plan.width or until - now > 5_000_000):
            raise ValueError("invalid pulse")
        for rank, line in enumerate(lines):
            m = _PREP.fullmatch(line) if type(line) is bytes else None
            if not m:
                raise ValueError("missing NPREP1")
            seq, stamp = map(int, m.groups()[:2])
            chain = warm[rank]
            if not (type(chain) is tuple and chain and 2 <= seq
                    and seq + len(chain) - 1 == self._writers[rank].sequence < 2**63 - 2
                    and m[3].decode("ascii") == self._generations[rank]
                    and plan.begin_ns <= stamp <= now < until):
                raise ValueError("stale or unbound NPREP1")
            previous_ack, expiry = plan.begin_ns, None
            for index, hold in enumerate(chain):
                if not (type(hold) is Warm and type(hold.ack) is bytes
                        and all(type(n) is int for n in (hold.sequence, hold.sent_ns,
                                                        hold.expires_ns, hold.duty))
                        and hold.sequence == seq + index and hold.duty == 0 and hold.release is False):
                    raise ValueError("missing warm HOLD")
                ack = _DRAIN.fullmatch(hold.ack)
                if not ack or ack[4] != m[3] or int(ack[1]) != hold.sequence:
                    raise ValueError("unbound NDRAIN2")
                seen, at = int(ack[2]), int(ack[3])
                if not (previous_ack <= hold.sent_ns <= seen <= at <= now
                        and at < hold.expires_ns <= hold.sent_ns + 350_000_000
                        and (expiry is None or at < expiry)
                        and (index != 0 or at <= stamp < hold.expires_ns)
                        and (index == 0 or stamp <= seen)):
                    raise ValueError("broken warm continuity")
                previous_ack, expiry = at, hold.expires_ns
            if until >= expiry:
                raise ValueError("warm HOLD expires too early")

    def _send(self, rank, rate, release, deadline=None):
        writer = self._writers[rank]
        previous = writer.sequence
        start = self._time()
        if deadline is not None and (start is None or start >= deadline or self._stop.is_set()):
            raise TimeoutError("publication cancelled")
        seq = None
        try:
            result = writer.send(_Decision(rate, release), retries=0)
            if type(result) is not int or result != previous + 1 or writer.sequence != result:
                raise ValueError("uncertain sequence")
            seq = result
        finally:
            end = self._time()
            self._writes.append(Write(rank, rate, release, start, end, seq))
        if start is None or end is None or (deadline is not None and end >= deadline):
            raise TimeoutError("write outside bounds")

    def _hold(self, failed=False):
        self._stop.set()
        self._probe.revoke()
        if self._held:
            return _HOLD
        self._held = True
        error = None
        for rank in range(4):
            try:
                self._send(rank, 0, True)
            except BaseException as exc:
                error = error or exc
        if failed or error:
            self._close_all()
        if error:
            raise error
        return _HOLD

    def revoke(self):
        # Stop any remaining fanout before waiting for a send already in progress.
        self._stop.set()
        with self._lock:
            return self._hold()

    def publish(self, snapshot, prepared, warm):
        """Return the internally computed proposal only after all four writes."""
        with self._lock:
            if self._used or self._stop.is_set():
                return self._hold()
            self._used = True
            try:
                now = self._time()
                if now is None:
                    raise ValueError("invalid clock")
                proposal = self._probe.decide(now, snapshot)
                if not any(proposal.duty):
                    self._hold()
                    return proposal
                deadline = proposal.until_ns
                self._ready(prepared, warm, now, deadline)
                if any(w.active is not True or type(w.sequence) is not int
                       or not 1 <= w.sequence < 2**63 - 2 for w in self._writers):
                    raise ValueError("unavailable rank")
                for rank, rate in enumerate(proposal.duty):
                    if self._stop.is_set() or self._armed(self._plan.operation, deadline) is not True:
                        return self._hold()
                    self._send(rank, rate, False, deadline)
                if self._stop.is_set():
                    return self._hold()
                return proposal
            except BaseException:
                self._hold(failed=True)
                raise
