# SPDX-License-Identifier: MIT
"""CPU model of one bounded 1-per-mille decode proposal. No I/O.

Feed exactly one candidate after the last first-content callback. Bind one
Probe to one already reserved operation in the caller's ledger. The caller
serializes the decision and immediate revocations with gateway ingress.
All bounds use the same monotonic ns clock after conservative conversion.
Unknown evidence is a reason to hold. A Proposal cannot arm a timer, publish
NIF1, confirm drain or attest that GPU work overlapped generation.
"""
from dataclasses import dataclass
from threading import Lock


_ZERO = (0, 0, 0, 0)
_LEGACY_TTL_NS = 350_000_000


def _positive(*values):
    return all(type(v) is int and v > 0 for v in values)


def _ids(values):
    return (type(values) is tuple and 1 <= len(values) <= 8
            and all(type(v) is str and v.strip() for v in values)
            and len(set(values)) == len(values))


@dataclass(frozen=True)
class Plan:
    """Lock the cohort, source identities and control-derived bounds in advance."""
    operation: str
    revision: int
    engine_generation: str
    rids: tuple[str, ...]
    width: int
    begin_ns: int
    end_ns: int
    max_pulse_ns: int
    ttft_ns: int
    gap_ns: int
    response_ns: int

    def __post_init__(self):
        if not (type(self.operation) is str and self.operation.strip()
                and type(self.engine_generation) is str and self.engine_generation.strip()
                and _ids(self.rids) and self.width in (1, 2, 4)
                and _positive(self.width, self.revision, self.begin_ns, self.end_ns,
                              self.max_pulse_ns, self.ttft_ns, self.gap_ns, self.response_ns)
                and self.begin_ns < self.end_ns and self.max_pulse_ns < _LEGACY_TTL_NS):
            raise ValueError("invalid isolated probe plan")


@dataclass(frozen=True)
class Evidence:
    # Conservative observation time and earliest expiry from this source alone.
    # The adapter must account for source lag, not date an old scrape on read.
    at_ns: int
    expires_ns: int


@dataclass(frozen=True)
class Gateway(Evidence):
    revision: int
    rids: tuple[str, ...]  # ordered active cohort, derived from the registry
    isolated: bool
    demand_clear: bool  # no new arrivals, queued requests or unresolved exits


@dataclass(frozen=True)
class Engine(Evidence):
    """Live evidence from one verified, contiguous source, never a run summary."""
    generation: str
    running: int
    waiting: int
    ctx_requests: int
    ctx_tokens: int
    generation_requests: int
    generation_tokens: int
    is_dummy: bool
    kv_permille: int
    pressure_clear: bool  # includes hysteresis and preemption evidence


@dataclass(frozen=True)
class Safety(Evidence):
    operation: str
    protections_ok: bool  # includes rollback, thermal and memory protection
    hold_acked: bool  # all four ranks at zero before the proposed pulse
    # Already enforced absolute upper bound, including any last in-flight
    # work, even if the publisher dies. A planned heartbeat is insufficient.
    stop_by_ns: int | None


@dataclass(frozen=True)
class Stream(Evidence):
    rid: str
    request_ns: int
    body_sent_ns: int  # confirmed complete write, not pre-write authorization
    first_text_ns: int  # first nonblank content, excluding reasoning
    last_text_ns: int
    worst_gap_ns: int  # largest closed gap between useful grouped deliveries
    progress_by_ns: int  # next cumulative-count deadline from matched controls
    active: bool


@dataclass(frozen=True)
class Snapshot:
    gateway: Gateway
    engine: Engine
    safety: Safety
    streams: tuple[Stream, ...]


@dataclass(frozen=True)
class Proposal:
    duty: tuple[int, int, int, int]
    until_ns: int
    reason: str


def _hold(reason):
    return Proposal(_ZERO, 0, reason)


def _decide(plan, now, sample):
    if not (_positive(now) and plan.begin_ns <= now < plan.end_ns
            and type(sample) is Snapshot and type(sample.gateway) is Gateway
            and type(sample.engine) is Engine and type(sample.safety) is Safety
            and type(sample.streams) is tuple and len(sample.streams) == len(plan.rids)
            and all(type(s) is Stream for s in sample.streams)):
        return _hold("invalid-snapshot")
    g, e, guard = sample.gateway, sample.engine, sample.safety
    stop = guard.stop_by_ns
    if not (guard.protections_ok is True and guard.hold_acked is True
            and type(guard.operation) is str and guard.operation == plan.operation
            and _positive(stop) and now < stop <= now + plan.max_pulse_ns
            and stop < plan.end_ns):
        return _hold("unsafe-pulse")
    for source in (g, e, guard, *sample.streams):
        if not (_positive(source.at_ns, source.expires_ns)
                and plan.begin_ns <= source.at_ns <= now < stop < source.expires_ns):
            return _hold("uncovered-source")
    if not (g.isolated is True and g.demand_clear is True and _positive(g.revision)
            and g.revision == plan.revision and _ids(g.rids) and g.rids == plan.rids):
        return _hold("gateway")
    if not (type(e.generation) is str and e.generation == plan.engine_generation
            and e.is_dummy is False and _positive(e.running, e.generation_tokens, e.generation_requests)
            and e.running == e.generation_requests == len(plan.rids)
            and type(e.waiting) is int and e.waiting == 0
            and type(e.ctx_requests) is int and e.ctx_requests == 0
            and type(e.ctx_tokens) is int and e.ctx_tokens == 0
            and type(e.kv_permille) is int and 0 <= e.kv_permille < 950
            and e.pressure_clear is True):
        return _hold("engine")
    for rid, s in zip(plan.rids, sample.streams):
        if not (type(s.rid) is str and s.rid == rid and s.active is True
                and _positive(s.request_ns, s.body_sent_ns, s.first_text_ns,
                              s.last_text_ns, s.progress_by_ns)
                and plan.begin_ns <= s.request_ns <= s.body_sent_ns
                <= s.first_text_ns <= s.last_text_ns <= s.at_ns
                and s.first_text_ns < min(g.at_ns, e.at_ns)):
            return _hold("unconfirmed-stream")
        if not (s.first_text_ns - s.request_ns <= plan.ttft_ns
                and type(s.worst_gap_ns) is int
                and 0 <= s.worst_gap_ns <= s.last_text_ns - s.first_text_ns
                and (s.worst_gap_ns == 0) == (s.first_text_ns == s.last_text_ns)
                and s.worst_gap_ns < plan.gap_ns
                and stop < min(s.last_text_ns + plan.gap_ns,
                               s.request_ns + plan.response_ns, s.progress_by_ns)):
            return _hold("group-quality")
    return Proposal((1,) * plan.width + (0,) * (4 - plan.width), stop, "decode")


class Probe:
    """One attempt per instance. A failed observation also spends the attempt."""

    def __init__(self, plan):
        if type(plan) is not Plan:
            raise ValueError("expected a fixed probe plan")
        self._plan = plan
        self._lock = Lock()

    def decide(self, now_ns, snapshot):
        with self._lock:
            plan, self._plan = self._plan, None
            if plan is None:
                return _hold("spent")
            return _decide(plan, now_ns, snapshot)

    def revoke(self):
        """Return immediate all-rank HOLD on ingress, finish, loss or deadline."""
        with self._lock:
            self._plan = None
            return _hold("revoked")
