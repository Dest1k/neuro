# SPDX-License-Identifier: MIT
"""Bind a drained LIVE19 gateway and one planned synthetic client per activation.

The operator owns read3, the uncovered-path checks, the existing client and
the independent recovery path. Called under the single stock operator lock.
"""
from time import CLOCK_BOOTTIME, clock_gettime_ns, sleep

from control_witness import CohortPlan, CohortWitness, delivered
from gateway_witness3 import Barrier, check, require
from impact386 import CONTENT, PROFILE

OTHER = ("health", "models", "tools", "clients", "cache_isolation",
         "limits", "governor", "no_errors")


def boot_ns():
    return clock_gettime_ns(CLOCK_BOOTTIME)


def stream_report(event, entry):
    """Check client exit and the planned answer. Gateway completion is separate."""
    require(type(event) is dict and type(event.get("code")) is int and event["code"] == 0)
    require(event["rid"] == entry["rid"])
    report = event["report"]
    delivered(report, entry)
    require(report["error"] is None and report["stream_id_consistent"] is True)
    require(report["profile_sha256"] == PROFILE and report["content_sha256"] == CONTENT)
    require(type(report["max_tokens"]) is int and report["max_tokens"] == 192
            and report["finish_reason"] == "length")
    return report


class Service:
    def __init__(self, drain, read3, isolated, probe, plans, *, clock=boot_ns):
        require(isinstance(drain, Barrier) and not drain.failed and not drain._archived)
        require(drain.lease is not None and drain.last["active"] == drain.last["pending"] == 0)
        self.pid, self.generation, self.lease = drain.pid, drain.generation, drain.lease
        self.last, self.end = dict(drain.last), drain.end
        self.completed_body = False
        self.read3, self.isolated, self.probe, self.clock = read3, isolated, probe, clock
        require(set(plans) == {"Q", "OBS"})
        self.plans = {k: CohortPlan([v]) for k, v in plans.items()}
        require(plans["Q"]["rid"] != plans["OBS"]["rid"])
        for entry in plans.values():
            require((entry["prompt_tokens"], entry["completion_tokens"]) == (371, 192))

    def _read(self):
        start = self.clock()
        row, begin, end = self.read3(self.pid, self.generation)
        check(row, self.pid, self.generation, begin, end)
        require(self.end < begin and start <= begin <= end <= self.clock() < self.lease[1])
        require(row["interval"] == list(self.lease) and row["revision"] == self.last["revision"])
        require(row["unknown"] == self.last["unknown"] and row["refused"] >= self.last["refused"])
        return row, begin, end

    def _idle(self):
        require(self.isolated() is True)
        row, begin, end = self._read()
        require(row["active"] == row["pending"] == 0)
        # A known exited client with a bad answer can still drain for return.
        # Only a RID-bound, authorized body may account for one extra delivery.
        require(all(row[k] == self.last[k] + int(self.completed_body)
                    for k in ("admitted", "completed")))
        self.completed_body = False
        self.last, self.end = dict(row), end
        return row, begin, end

    def facts(self):
        row, _, _ = self._idle()
        return dict(clients_drained=row["active"] == row["pending"] == 0,
                    admission_closed=row["interval"] == list(self.lease))

    def after_measurement(self, witness):
        """Join a verified, settled LIVE19 measurement before returning to Q."""
        require(not self.completed_body and isinstance(witness, CohortWitness))
        require(witness.phase == "settled" and witness.lease == self.lease)
        require(self.end < witness.end and witness.unknown == self.last["unknown"])
        require((witness.pid, witness.generation, witness.revision) ==
                (self.pid, self.generation, self.last["revision"]))
        require((witness.admitted, witness.completed) ==
                (self.last["admitted"], self.last["completed"]))
        require(self.isolated() is True)
        row, begin, end = self._read()
        require(witness.observe(row, begin, end) == "settled")
        self.last, self.end = dict(row), end

    def accept(self, target, cid, inv, limit):
        # Consume before passing control to the client. Never retry a lost exit.
        require(target in self.plans and type(limit) is int and cid and inv)
        plan = self.plans.pop(target)
        entry, = plan.entries.values()
        until = min(self.lease[1], limit * 10**9)
        witness = CohortWitness(self.pid, self.generation, self.lease, *self._idle(),
                                plan=plan, max_lease_ns=self.lease[1] - self.lease[0])
        require(witness.observe(*self._read(), event="headers") == "headers")
        require(self.clock() < until)

        def body(rid, hold):
            # Called after complete HTTP 100 and independent HOLD, before body.
            phase = witness.observe(*self._read(), event="body", proof=dict(rid=rid, hold=hold))
            require(phase == "body" and self.clock() < until)
            return True

        event, evidence = self.probe(target, cid, inv, until, entry, body)
        require(type(event) is dict and type(event.get("code")) is int)
        require(event.get("rid") == entry["rid"] and witness.phase == "body")
        self.completed_body = True
        report = stream_report(event, entry)
        phase = witness.observe(*self._read(), event="delivered", proof=report)
        # The gateway may record completion after client EOF. Only read state.
        while phase == "finishing":
            require(self.clock() + 10_000_000 < until)
            sleep(0.01)
            phase = witness.observe(*self._read())
        require(phase == "delivered")
        require(self.isolated() is True)
        row, begin, end = self._read()
        require(witness.observe(row, begin, end, event="settled", proof=True) == "settled")
        self.last, self.end = dict(row), end
        self.completed_body = False
        require(self.clock() < until and evidence["id"] == cid and evidence["inv"] == inv)
        require(all(evidence.get(k) is True for k in OTHER))
        return dict(id=cid, inv=inv, stream=True, **{k: evidence[k] for k in OTHER})
