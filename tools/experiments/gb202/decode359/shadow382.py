# SPDX-License-Identifier: MIT
"""Passive two-stream replay. No output to an executor and no scheduling.

One dispatcher owns both captures, source updates and revocations. Each
channel is bound to a different stream at creation. All times must already
be conservative guest CLOCK_BOOTTIME ns. The caller handles source loss,
demand, expiry and transport closure even if no further frame arrives.
"""
from collections import deque
from dataclasses import dataclass
import time

from .probe359 import Engine, Gateway, Probe, Safety, Snapshot, Stream
from .tap359 import Capture


@dataclass(frozen=True)
class Slot:
    rid: str
    request_ns: int
    progress_by_ns: int
    expires_ns: int
    active: bool
    # Optional independent cross-check. The S frame supplies the actual time.
    body_sent_ns: int | None = None


@dataclass(frozen=True)
class Controls:
    gateway: Gateway
    engine: Engine
    safety: Safety
    slots: tuple[Slot, Slot]
    clock_id: int


class _Channel(Capture):
    def __init__(self, rid, pair):
        super().__init__(self._progress, self._lost)
        # Capture needs only the last count. Keep the delivery audit elsewhere.
        self.groups = deque(maxlen=1)
        self.rid, self.pair = rid, pair
        self.first = self.latest = self.gap = self.received = 0

    def _lost(self):
        self.pair.revoke(self.reason)

    def feed(self, raw, now):
        if self.pair.stopped is None and self.pair.advance(now):
            super().feed(raw, now)

    def _progress(self, capture, now):
        stamp = capture.groups[-1][0]
        if self.first:
            self.gap = max(self.gap, stamp - self.latest)
        else:
            self.first = stamp
        self.latest, self.received = stamp, now
        self.pair.on_content()

    def stream(self, slot):
        if (type(slot) is not Slot or slot.rid != self.rid or
                (slot.body_sent_ns is not None and
                 (type(slot.body_sent_ns) is not int or slot.body_sent_ns != self.sent))):
            raise ValueError("unbound stream")
        return Stream(self.received, slot.expires_ns, self.rid, slot.request_ns,
                      self.sent, self.first, self.latest, self.gap, slot.progress_by_ns,
                      slot.active)


class Shadow:
    """Assess at the second first-content callback, at most once.

    Replace controls with an immutable, already available snapshot on
    source updates. Missing or stale data consumes the opportunity. Only
    the historical classification is retained, never a usable proposal.
    """
    def __init__(self, plan, *, clock=lambda: time.clock_gettime_ns(time.CLOCK_BOOTTIME)):
        if len(plan.rids) != 2:
            raise ValueError("two planned streams required")
        self._probe = Probe(plan)
        self._clock = clock
        self._last = plan.begin_ns
        self.controls = None
        self.stopped = self.outcome = self.decision_ns = None
        self.channels = tuple(_Channel(rid, self) for rid in plan.rids)

    def revoke(self, reason="demand"):
        if self.stopped is None:
            self.stopped = reason or "revoked"
            self._probe.revoke()

    def advance(self, now):
        if type(now) is not int or now < self._last:
            self.revoke("time-order")
            return False
        self._last = now
        return True

    def on_content(self):
        if self.stopped or self.decision_ns is not None or not all(c.first for c in self.channels):
            return
        try:
            sources = self.controls
            if (type(sources) is not Controls or type(sources.clock_id) is not int or
                    sources.clock_id != time.CLOCK_BOOTTIME or
                    type(sources.slots) is not tuple or len(sources.slots) != 2):
                self.revoke("sources")
                return
            streams = tuple(c.stream(s) for c, s in zip(self.channels, sources.slots))
            snap = Snapshot(sources.gateway, sources.engine, sources.safety, streams)
            now = self._clock()
            if self.stopped or not self.advance(now):
                return
            self.decision_ns = now
            self.outcome = self._probe.decide(now, snap).reason
        except Exception:
            # A failed observer must not break delivery of the client response.
            self.revoke("assembly")
