# SPDX-License-Identifier: MIT
"""Standalone calibration branch for a stock, already loaded TP4 service.

No command line, service switch, model endpoint or authority source. The
existing operator owns notice, access, the separate return resident, device
mapping, idle evidence and the spent-operation journal. See README.md.
"""
from dataclasses import dataclass
from decimal import Decimal
import re
from threading import Event, Thread
from time import CLOCK_BOOTTIME, clock_gettime_ns, monotonic_ns, sleep

from .idle665 import Idle
from .pulse import MS, SECOND, pulse, require

GAP = 50 * MS                  # existing strict registry observation bound
DRAIN = 55 * SECOND
RETURN = 214 * SECOND          # must remain outside the operating interval


def boot():
    return clock_gettime_ns(CLOCK_BOOTTIME)


@dataclass(frozen=True)
class Binding:
    operation: str
    native_sha: str
    devices: tuple
    inference: tuple
    gateway: tuple            # pid, generation, open revision
    history: tuple            # at, exact reconciled unknown count for this gateway
    cutoff: int               # CLOCK_BOOTTIME, end of operator work
    expires: int              # CLOCK_BOOTTIME, independent recovery envelope
    cancelled: tuple = ()     # independently reconciled status420 history, if present



@dataclass(frozen=True)
class Returned:
    bound: Binding
    group_empty: bool         # no experimental PID or pending launch
    contexts_absent: bool     # NVML confirmed after reset
    inference: tuple          # same identities including birth times at the port
    stock: str                # idle, or yielding to real post-open demand
    protections: bool         # includes ACL, service layout, hardware limits
    before: dict              # open registry immediately before B64 health()
    http: tuple               # models, health, unauthenticated models
    marker_installed: bool    # resident proof, False requires verified non-installation


def returned(proof, bound, row, idle, *, recovering=False, isolate_failed=False):
    """Check stock252 evidence. These GETs do not request generation."""
    require(isinstance(proof, Returned) and proof.bound == bound
            and proof.group_empty is proof.contexts_absent is proof.protections is True
            and proof.inference == bound.inference and proof.http == (200, 200, 401)
            and proof.stock in ("idle", "hot", "delegated")
            and type(proof.marker_installed) is bool, "stock verification failed")
    before = proof.before
    if proof.marker_installed:
        idle.reopened(before, recovering=recovering)
    else:
        require(recovering is True and isolate_failed is True, "unexpected unclosed return")
        idle.unchanged(before)
    idle.serving(row)
    require(before["admitted"]+2 <= row["admitted"] and
            before["completed"]+2 <= row["completed"], "service reads missing")
    if proof.stock != "idle":
        require(before["active"] or row["admitted"] > before["admitted"]+2,
                "no new demand for yielding stock")
    require(boot() < bound.expires, "late return")


def read(owner, bound):
    row, begin, end = owner.read()
    now = boot()
    require(type(begin) is type(end) is int and
            0 < begin <= row["at"] <= end <= now < begin + GAP, "stale registry")
    if row["interval"] is not None:
        require(row["interval"][0] <= begin and end < row["interval"][1],
                "read crossed isolation boundary")
    require((row["pid"], row["generation"]) == bound.gateway[:2], "foreign gateway")
    return row


def counters(owner, bound, *, held):
    """Check stock readiness before HOLD and confirmed suspension afterwards.

    metrics returns the complete verified text, outside the registry reader.
    """
    require(owner.quiet(bound, held=held) is True, "engine or direct route busy")
    raw = owner.metrics(bound)
    require(type(raw) is str and raw.endswith("\n") and len(raw) <= 8*1024*1024,
            "incomplete metrics")
    values = {}
    idle = {"num_requests_running", "num_requests_waiting", "num_requests_swapped",
            "num_preemptions_total"}
    required = (idle - {"num_requests_swapped"}) | {"prompt_tokens_total",
                                                     "generation_tokens_total"}
    for line in raw.splitlines():
        if not line.startswith("vllm:"):
            continue
        key = re.match(r"vllm:(\w+)", line)
        if not key or key[1] not in required | idle:
            continue
        name = key[1]
        sample = re.fullmatch(r"\{([^{}]+)\}[ \t]+([0-9.eE+-]{1,39})[ \t]*", line[key.end():])
        require(name not in values and sample, "ambiguous engine sample")
        labels = tuple(sorted(sample[1].split(",")))
        require(len(labels) == 2 and labels[0] == 'engine="0"'
                and re.fullmatch(r'model_name="[^"\\]+"', labels[1]), "ambiguous engine labels")
        value = Decimal(sample[2])
        require(0 <= value < 2**63 and value == value.to_integral_value()
                and (name not in idle or value == 0), "busy or preempted engine")
        values[name] = labels, int(value)
    require(required <= values.keys(), "missing engine counters")
    require(len({labels for labels, _ in values.values()}) == 1, "mixed engine labels")
    return values


class Watch:
    """Single registry reader while isolated. A missed observation latches loss."""
    def __init__(self, owner, bound, idle):
        self.owner, self.bound, self.idle = owner, bound, idle
        self.done = Event()
        self.lost = Event()
        self.fleet = self.error = self.baseline = None
        self.last = 0
        self.withdrawn = owner.withdrawn    # latched by the external admission guard
        self.thread = Thread(target=self._sample, daemon=True)

    def _sample(self):
        try:
            while not self.done.wait(.005):
                row = read(self.owner, self.bound)
                self.observe(row)
                require(self.safe(), "lost protection")
        except BaseException as exc:
            self.error = exc
            self.lost.set()
            current = self.fleet
            if current is not None:
                current.revoke("registry")

    def observe(self, row):
        # A late read cannot fill a gap even if its own stamp is recent.
        self.idle.check(row)
        require(boot() < self.last + GAP, "registry observation gap")
        self.last = row["at"]

    def __enter__(self):
        row = read(self.owner, self.bound)
        self.last = self.idle.latest
        self.observe(row)
        self.thread.start()
        return self

    def safe(self):
        # protected reads a nonblocking latch independent of metrics and HOLD.
        return (not self.withdrawn.is_set() and not self.lost.is_set() and self.thread.is_alive()
                and boot() < min(self.last+GAP, self.bound.cutoff)
                and self.owner.protected(self.bound) is True
                and not self.withdrawn.is_set() and not self.lost.is_set()
                and boot() < min(self.last+GAP, self.bound.cutoff))

    def covers(self, until):
        # Do not compare absolute BOOTTIME and MONOTONIC timestamps.
        left = until - monotonic_ns()
        return (0 < left and self.safe()
                and boot()+left < min(self.last+GAP, self.bound.cutoff))

    def require_reserve(self, deadline):
        require(self.safe() and boot()+deadline-monotonic_ns()+10*SECOND < self.bound.cutoff,
                "insufficient retirement reserve")

    def bind(self, fleet):
        require(self.fleet is None and self.safe(), "not isolated")
        self.fleet = fleet

    def unbind(self):
        self.fleet = None

    def before_grant(self):
        # Recheck engine counters and direct coverage after slow preparation.
        require(self.baseline is not None and counters(self.owner, self.bound, held=True) == self.baseline
                and self.safe(), "demand before pulse")

    def __exit__(self, kind, value, tb):
        self.done.set()
        self.thread.join(.25)
        if kind is None:
            if self.error is not None:
                raise self.error
            require(not self.thread.is_alive() and not self.lost.is_set()
                    and boot() < min(self.last+GAP, self.bound.cutoff)
                    and not self.withdrawn.is_set()
                    and self.owner.protected(self.bound) is True, "lost isolation at exit")


def run(owner, kit, bound):
    """Run only inside an externally authorized, one-use B64-style reservation.

    owner.claim consumes the durable operation *before* any access change.
    owner.finish notifies the independent resident once and verifies its
    return. It is not the fallback and must not interrupt accepted work.
    """
    require(isinstance(bound, Binding) and type(bound.operation) is str and bound.operation
            and bound.devices == kit.devices and bound.inference == kit.inference
            and len(set(bound.devices)) == len(set(bound.inference)) == 4
            and kit.native_sha == bound.native_sha, "unbound kit")
    require(type(bound.native_sha) is str and len(bound.native_sha) == 64
            and all(c in "0123456789abcdef" for c in bound.native_sha), "missing package pin")
    require(boot()+DRAIN+50*SECOND < bound.cutoff <= bound.expires-RETURN, "short window")
    row = read(owner, bound)
    require(row["revision"] == bound.gateway[2] and 0 < bound.history[0] < row["at"],
            "unbound historical snapshot")
    idle = Idle(row, unknown_floor=bound.history[1], cancelled=bound.cancelled)
    recovery = Idle(row, unknown_floor=bound.history[1], cancelled=bound.cancelled)
    require(not (row["active"] or row["pending"]), "defer while serving")
    require(not owner.withdrawn.is_set(), "operation revoked")
    require(owner.claim(bound) is True, "operation unavailable")
    first = None
    guarded = False
    isolated = False
    try:
        require(owner.guard_ready(bound) is True, "independent return unavailable")
        require(not owner.withdrawn.is_set(), "withdrawn before closure")
        guarded = True
        interval = owner.isolate(bound)
        isolated = True
        require(0 < interval[0] <= boot() < bound.cutoff
                and interval[1] >= bound.cutoff + RETURN and interval[1] <= bound.expires,
                "return not covered")
        while True:
            require(not owner.withdrawn.is_set() and boot() < interval[0] + DRAIN
                    and owner.covered(bound) is True,
                    "drain timeout or lost access protection")
            if idle.drain(read(owner, bound), interval):
                break
            sleep(.01)
        with Watch(owner, bound, idle) as gate:
            gate.baseline = counters(owner, bound, held=False)
            require(boot() < interval[0]+DRAIN, "late drain")
            require(gate.safe() and owner.hold_stock(bound) is True and gate.safe(),
                    "stock HOLD unconfirmed")
            require(counters(owner, bound, held=True) == gate.baseline, "not idle after stock HOLD")
            report = pulse(kit, bound.operation, gate, owner.record)
            require(counters(owner, bound, held=True) == gate.baseline, "changed engine counters")
        gate.observe(read(owner, bound))
    except BaseException as exc:
        first = exc
        raise
    finally:
        try:
            # The resident has its own alarm. It reconciles the actual process
            # group and device owners even if our worker receipt never arrived.
            require(owner.finish(bound) is True, "return unconfirmed")
            if guarded:
                proof = owner.restored(bound)
                # The trial may have lost its registry chain. Verify recovery
                # independently against the original open activation.
                after = read(owner, bound)
                returned(proof, bound, after, idle if first is None else recovery,
                         recovering=first is not None, isolate_failed=not isolated)
        except BaseException as error:
            if first is None:
                raise
            first.add_note("return unconfirmed: " + type(error).__name__)
    require(not owner.withdrawn.is_set(), "late withdrawal")
    return report
