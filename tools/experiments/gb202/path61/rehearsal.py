"""Synthetic end-to-end PATH61 model. No network, subprocess, host or GPU calls."""

from dataclasses import dataclass

from gateway_admission3 import Admission
from gateway_witness3 import Barrier

NS = 1_000_000_000
GATEWAY_SHA = "c58c23eaabbc5fa9a39141c091478c94f9890e6c573578bcdb108c7c437c16eb"
OLD_GATEWAY_SHA = "4e06f2be10ae38f13ce773135064bc65ea1bf4df59925c4ccecc063167eb8f2d"


class Refusal(RuntimeError):
    pass


def require(ok, reason):
    if not ok:
        raise Refusal(reason)


@dataclass(frozen=True)
class Manifest:
    gateway_sha: str = GATEWAY_SHA
    gateway_pid: int = 4200
    gateway_generation: str = "a" * 32
    boot: str = "b" * 64
    build: str = "BCEXIT7"
    device: int = 0


class Authority:
    def __init__(self):
        self.independent = []
        self.allowed = True

    def review(self, text):
        self.independent.append(text)

    def replace(self):
        self.allowed = False

    def stop(self):
        self.allowed = False

    def check(self):
        require(self.allowed, "authority recalled")


class Sources:
    def __init__(self):
        self.package_active = False
        self.persistent = False
        self.timers = {
            "apt-daily": "active",
            "apt-daily-upgrade": "disabled",
            "metadata": "active",
        }
        self.saved = None

    def pause(self):
        require(not self.package_active, "package transaction active")
        if self.saved is None:
            self.saved = dict(self.timers)
        for name, state in tuple(self.timers.items()):
            if state == "active":
                self.timers[name] = "paused"

    def restore(self):
        if self.saved is not None:
            self.timers = self.saved
            self.saved = None

    def power_on(self):
        return {
            "install": False,
            "restart": False,
            "catchup": bool(self.persistent),
        }


def check_recovery_timer(timers, own, horizon):
    for timer in timers:
        if not timer["active"] or timer["next"] > horizon:
            continue
        exact = (
            timer["state"] == "waiting"
            and all(timer[k] == own[k] for k in ("unit", "service", "next"))
        )
        require(exact, "competing timer")


class Rehearsal:
    def __init__(self, manifest=None):
        self.manifest = manifest or Manifest()
        self.authority = Authority()
        self.sources = Sources()
        self.gateway = Admission()
        self.clock = 10
        self.tokens = []
        self.barrier = None
        self.lease = None
        self.window_start = None
        self.marker = False
        self.filter = False
        self.drained = False
        self.srb_hold = False
        self.stock_running = True
        self.stock_contexts = [0, 1, 2, 3]
        self.stock_generation = 0
        self.neuro_context = False
        self.spent = set()
        self.cleared = set()
        self.nonces = set()
        self.t_clear_at = None
        self.opened_at = None
        self.response = False
        self.inflight = None
        self.event_spent = False
        self.event = "synthetic-path61-event"

    def advance(self, seconds):
        require(seconds >= 0, "monotonic clock")
        self.clock += int(seconds * NS)

    def prepare(self, accepted=True):
        require(not self.event_spent and self.inflight is None, "event already spent")
        require(self.manifest.gateway_sha == GATEWAY_SHA, "stale gateway")
        require(self.manifest.build == "BCEXIT7" and self.manifest.device == 0, "manifest")
        self.sources.pause()
        self.event_spent = True
        self.inflight = self.event
        if accepted:
            token, refusal = self.gateway.decide(lambda: (None, None))
            require(token is not None and refusal is None, "initial admission")
            self.tokens.append(token)
        row = self.gateway.snapshot(None, 0)
        row.update(pid=self.manifest.gateway_pid,
                   generation=self.manifest.gateway_generation, at=self.clock)
        self.barrier = Barrier(
            self.manifest.gateway_pid,
            self.manifest.gateway_generation,
            row,
            self.clock - 1,
            self.clock,
        )

    def close(self):
        self.authority.check()
        require(self.barrier is not None and self.lease is None, "window already used")
        self.window_start = self.clock
        self.lease = [self.clock, self.clock + 300 * NS]
        self.marker = self.filter = True
        self.gateway.observe(self.lease)

    def refuse_new(self):
        require(self.lease is not None, "maintenance not active")
        token, refusal = self.gateway.decide(lambda: (self.lease, "503 synthetic"))
        require(token is None and refusal is not None, "new work admitted")
        return refusal

    def drain(self):
        require(self.lease is not None and not self.drained, "invalid drain")
        for token in self.tokens:
            self.gateway.finish(token, True)
        self.tokens.clear()
        row = self.gateway.snapshot(self.lease, 0)
        row.update(pid=self.manifest.gateway_pid,
                   generation=self.manifest.gateway_generation, at=self.clock)
        begin = max(self.window_start, self.clock - 1)
        self.drained = self.barrier.observe(row, begin, self.clock, tuple(self.lease))
        require(self.drained, "application not drained")

    def hold(self):
        require(self.drained and not self.neuro_context, "GPU hold refused")
        require(self.stock_running and not self.srb_hold, "stock already held")
        self.stock_running = False
        self.stock_contexts = []
        self.srb_hold = True
        self.stock_generation += 1

    def grant(self, stage, nonce):
        self.authority.check()
        require(stage in ("t", "c") and stage not in self.spent, "stage replay")
        require(self.lease is not None and self.clock < self.lease[1], "stage expired")
        require(self.drained and self.srb_hold and not self.neuro_context, "GPU busy")
        require(self.manifest.gateway_sha == GATEWAY_SHA and self.manifest.build == "BCEXIT7",
                "changed build")
        require(self.manifest.gateway_pid == self.barrier.pid
                and self.manifest.gateway_generation == self.barrier.generation,
                "gateway generation changed")
        require(nonce not in self.nonces, "nonce replay")
        if stage == "c":
            require("t" in self.cleared and self.t_clear_at is not None, "T.clear missing")
            require(self.clock - self.t_clear_at < 5 * NS, "T.clear stale")
        self.spent.add(stage)
        self.nonces.add(nonce)
        self.neuro_context = True

    def clear(self, stage):
        require(stage in self.spent and stage not in self.cleared, "invalid clear")
        require(self.neuro_context, "stage not running")
        self.neuro_context = False
        self.cleared.add(stage)
        if stage == "t":
            self.t_clear_at = self.clock

    def reopen(self, *, abort=False):
        require(self.lease is not None, "nothing to reopen")
        require(not self.neuro_context, "NEURO context still present")
        if not abort:
            require(self.spent == {"t", "c"} and self.cleared == {"t", "c"}, "incomplete pair")
        self.marker = self.filter = False
        self.gateway.observe(None)
        self.srb_hold = False
        self.stock_running = True
        self.stock_contexts = [0, 1, 2, 3]
        self.stock_generation += 1
        self.sources.restore()
        self.opened_at = self.clock

    def cancel(self):
        if self.lease is None:
            self.sources.restore()
            return
        self.neuro_context = False
        self.reopen(abort=True)

    def verify(self):
        require(self.opened_at is not None, "not reopened")
        require(not self.marker and not self.filter, "partial restriction")
        require(not self.neuro_context and not self.srb_hold, "GPU not released")
        require(self.stock_running and self.stock_contexts == [0, 1, 2, 3], "stock not restored")
        if not self.response:
            token, refusal = self.gateway.decide(lambda: (None, None))
            require(token is not None and refusal is None, "model response failed")
            self.gateway.finish(token, True)
            self.response = True
        elapsed = self.clock - self.window_start
        within = elapsed <= 300 * NS
        self.inflight = None
        return {
            "ok": within,
            "access_open": True,
            "response": True,
            "resources": True,
            "elapsed_ns": elapsed,
            "admitted": self.gateway.admitted,
            "completed": self.gateway.completed,
            "unknown": self.gateway.unknown,
            "refused": self.gateway.refused,
            "timers": dict(self.sources.timers),
            "stock_generation": self.stock_generation,
        }
