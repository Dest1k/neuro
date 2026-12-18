"""Offline model of probe admission. No socket collector or live permission.

A serialized caller supplies independent client and listener evidence. Tokens
are opaque generations, not fd numbers. The listener sequence and its count
must originate before any possible loss. Every operation uses monotonic ns.
"""
from dataclasses import dataclass


class Revoked(RuntimeError):
    """Terminal cancellation for the entire comparison."""


@dataclass(frozen=True)
class Flow:
    namespace: int
    source: int
    source_port: int
    destination: int
    destination_port: int


@dataclass(frozen=True)
class Probe:
    flow: Flow
    client_cookie: int
    client_generation: int


@dataclass(frozen=True)
class Accepted:
    sequence: int
    generation: int
    at_ns: int
    flow: Flow  # normalized to client -> listener at acceptance
    server_cookie: int


def _positive(value):
    return type(value) is int and value > 0


def _valid(flow):
    return (type(flow) is Flow and _positive(flow.namespace)
            and _positive(flow.source) and _positive(flow.destination)
            and _positive(flow.source_port) and flow.source_port <= 65535
            and _positive(flow.destination_port) and flow.destination_port <= 65535)


class ProbeGuard:
    """One comparison, a single observer generation, one or more waves.

    No waiting loop. The supervisor must continue to call check throughout
    every phase, including waits, and abort on timeout or lost supervision.
    """

    def __init__(self, generation, client_generation, namespace, address, port, start_ns, until_ns,
                 plan=(1, 1, 2)):
        if not (all(_positive(i) for i in
                    (generation, client_generation, namespace, address, port, start_ns, until_ns))
                and port <= 65535 and start_ns < until_ns and type(plan) is tuple
                and plan and all(type(n) is int and n in (1, 2) for n in plan)):
            raise Revoked("invalid initial evidence")
        self.generation = generation
        self.client_generation = client_generation
        self.listener = namespace, address, port
        self.plan, self.wave = plan, 0
        self.now = self.last_accept = self.sealed = start_ns
        self.deadline = self.until = until_ns
        self.count = 0
        self.phase = "idle"
        self.cookies, self.flows = set(), set()
        self.pending, self.connected, self.accepted = {}, set(), {}

    def revoke(self, reason="withdrawn"):
        self.phase = "revoked"
        raise Revoked(reason)

    def _need(self, ok, reason):
        if not ok:
            self.revoke(reason)

    def _tick(self, now):
        self._need(self.phase not in ("revoked", "closed"), "terminal")
        self._need(_positive(now) and self.now <= now < self.deadline, "clock or deadline")
        self.now = now

    def check(self, now, generation, client_generation, produced, lost):
        """Use a synchronized count after draining through the same boundary."""
        self._tick(now)
        self._need(_positive(generation) and generation == self.generation
                   and _positive(client_generation) and client_generation == self.client_generation,
                   "generation changed")
        self._need(type(lost) is int and lost == 0 and type(produced) is int
                   and produced == self.count, "missing or extra event")
        self.sealed = now

    def arm(self, now, probes, deadline):
        """Reserve exclusive, still-held local bindings before connect."""
        self._tick(now)
        self._need(self.phase == "idle" and type(probes) is tuple and self.wave < len(self.plan)
                   and len(probes) == self.plan[self.wave]
                   and _positive(deadline) and now < deadline <= self.until, "invalid wave")
        for p in probes:
            self._need(type(p) is Probe and _valid(p.flow)
                       and _positive(p.client_cookie) and p.client_cookie not in self.cookies
                       and _positive(p.client_generation) and p.client_generation == self.client_generation,
                       "client identity")
            f = p.flow
            self._need((f.namespace, f.destination, f.destination_port) == self.listener
                       and f.source == f.destination and f.source_port != f.destination_port
                       and f not in self.flows, "not a unique local binding")
            self.cookies.add(p.client_cookie)
            self.flows.add(f)
            self.pending[f] = p
        self.armed, self.deadline, self.phase = now, deadline, "waiting"

    def connected_probe(self, now, probe):
        """Read back the still-open client after connect, independent of accept."""
        self._tick(now)
        self._need(self.phase == "waiting" and type(probe) is Probe and _valid(probe.flow)
                   and _positive(probe.client_cookie) and _positive(probe.client_generation)
                   and self.pending.get(probe.flow) == probe and probe.flow not in self.connected,
                   "unexpected client")
        self.connected.add(probe.flow)

    def accept(self, now, event):
        """Supply every accept, including those outside a planned wave."""
        self._tick(now)
        self._need(self.phase == "waiting" and type(event) is Accepted
                   and _positive(event.generation) and event.generation == self.generation
                   and _positive(event.sequence) and event.sequence == self.count + 1
                   and _positive(event.at_ns) and max(self.sealed, self.armed) < event.at_ns <= now
                   and self.last_accept <= event.at_ns,
                   "unexpected accept or lost event")
        self._need(_valid(event.flow) and event.flow in self.pending
                   and event.flow not in self.accepted and _positive(event.server_cookie)
                   and event.server_cookie not in self.cookies, "ambiguous socket")
        self.last_accept = event.at_ns
        self.count += 1
        self.cookies.add(event.server_cookie)
        self.accepted[event.flow] = event

    def begin_http(self, now, generation, client_generation, produced, lost):
        """Return synthetic pairings only after both sides of the wave match."""
        self.check(now, generation, client_generation, produced, lost)
        self._need(self.phase == "waiting" and self.pending.keys() == self.connected
                   and self.pending.keys() == self.accepted.keys(), "incomplete pairing")
        self.phase = "running"
        return tuple((p.client_cookie, self.accepted[f].server_cookie,
                      self.accepted[f].at_ns) for f, p in self.pending.items())

    def finish_wave(self, now, generation, client_generation, produced, lost):
        self.check(now, generation, client_generation, produced, lost)
        self._need(self.phase == "running", "wave not running")
        self.wave += 1
        self.pending.clear()
        self.connected.clear()
        self.accepted.clear()
        self.phase = "idle"
        self.deadline = self.until

    def close(self, now, generation, client_generation, produced, lost):
        self.check(now, generation, client_generation, produced, lost)
        self._need(self.phase == "idle" and self.wave == len(self.plan), "unfinished comparison")
        self.phase = "closed"
