# SPDX-License-Identifier: MIT
"""First positive decision after close_serial, called inside RequestGate._send.

Use one instance per group. Existing checks, audits and TTL calculation still
precede this call. Snapshot timestamps and the publisher must share a clock.
Readiness and validity callbacks must never reacquire the gate or phase lock.
"""
from fanout import publish
from fresh128 import FRESH26_NS, RANKS, Fresh128Observation, resume_fresh128


class Resume:
    def __init__(self, gate, version, sample, ready, valid):
        self.gate = gate
        self.version = version
        self.sample = sample
        self.ready = ready
        self.valid = valid
        self.used = False
        self.last = None

    def _settled(self):
        g = self.gate
        return (not g.failed and not (g._open or g._pending or g._uncertain)
                and (g._epoch, g._revision) == self.version)

    def send(self, previous, writers, decision, epoch, begin, deadline, clock, close_all):
        """Return the normal fanout frame. Any failure closes all writers once."""
        closed = False

        def abort():
            nonlocal closed
            if not closed:
                closed = True
                self.used = True
                self.last = None
                close_all()

        def current():
            return (self.valid() is True and self.ready() == RANKS and self._settled()
                    and epoch == self.version[0])

        try:
            if decision.permille != 1000 or not current():
                raise RuntimeError("invalid resume")
            if (tuple(writers) != RANKS or
                    previous["sequences"] != {k: w.sequence for k, w in writers.items()}):
                raise RuntimeError("superseded previous frame")
            if self.used:
                # A renewal follows the immediately preceding successful frame.
                # A new HOLD requires another delivered group and observation.
                if (self.last is None or previous is not self.last or
                        previous["duty"] != [1000]*4 or previous["epoch"] != epoch):
                    raise RuntimeError("spent resume")
                self.last = publish(RANKS, writers, decision, epoch, begin, deadline,
                                    clock, abort)
                return self.last

            self.used = True
            if (type(self.sample) is not Fresh128Observation
                    or type(self.sample.fresh_since_ns) is not int
                    or not 0 <= self.sample.fresh_since_ns <= begin):
                raise ValueError("unbound time")
            expiry = min(deadline, self.sample.fresh_since_ns + FRESH26_NS)
            last_check = begin

            def stamp():
                nonlocal last_check
                now = clock()
                if type(now) is not int or not last_check <= now < expiry:
                    raise TimeoutError("stale group or clock regression")
                last_check = now
                return now

            def held():
                return previous["duty"] == [0]*4

            def before_write(rank):
                if not current() or not held():
                    return False
                stamp()
                return True

            def first(permit):
                if not permit():
                    return False
                self.last = publish(RANKS, writers, decision, epoch, begin, expiry, stamp, abort,
                                    before_write=before_write)
                return True

            if not resume_fresh128(
                    version=self.version, observe=lambda: self.sample, delivered=self._settled,
                    revision=lambda: (self.gate._epoch, self.gate._revision), ranks=self.ready,
                    no_old_grant=held, clock=stamp, publish=first):
                raise RuntimeError("no fresh resume")
            return self.last
        except BaseException:
            abort()
            raise
