"""Application witness for one serialized maintenance control or planned cohort.

Use the same lock for sampling and advancing phases. Caller independently
verifies the live marker, worker, transport, engine and receipt. No GPU grant.
"""

from re import fullmatch
from types import MappingProxyType

from gateway_witness3 import check, require


def delivered(result, expected=None):
    """Call with the operator's measurements for the fixed payload or planned RID."""
    require(type(result) is dict)
    require(result.get("ok") is True and result.get("digest_match") is True)
    require(result.get("http_status") == 200 and result.get("error_free") is True)
    require(all(type(result.get(k)) is int for k in ("http_status", "prompt_tokens", "completion_tokens")))
    tokens = (371, 64) if expected is None else (expected["prompt_tokens"], expected["completion_tokens"])
    require((result.get("prompt_tokens"), result.get("completion_tokens")) == tokens)
    if expected is not None:
        require(result.get("rid") == expected["rid"]
                and result.get("body_sha256") == expected["body_sha256"])
        require(result.get("assignment_match") is True and result.get("answer_correct") is True)
    times = [result.get(k) for k in ("body_ns", "headers_ns", "content_first_ns",
                                       "done_ns", "eof_ns", "finish_ns")]
    require(all(type(x) is int and x > 0 for x in times))
    require(all(a < b for a, b in zip(times, times[1:])))


class ControlWitness:
    def __init__(self, pid, generation, lease, base, begin, end, *, max_lease_ns):
        check(base, pid, generation, begin, end)
        require(type(pid) is int and pid > 1 and type(generation) is str)
        require(len(generation) == 32 and all(c in "0123456789abcdef" for c in generation))
        require(end - begin < 50_000_000 and base["revision"] > 0)
        require(type(lease) is tuple and len(lease) == 2 and base["interval"] == list(lease))
        require(all(type(x) is int and x > 0 for x in lease))
        require(base["active"] == base["pending"] == 0)
        require(type(max_lease_ns) is int and 0 < lease[1] - lease[0] <= max_lease_ns)
        self.pid, self.generation, self.lease = pid, generation, tuple(lease)
        self.revision = base["revision"]
        self.admitted, self.completed = base["admitted"], base["completed"]
        self.unknown, self.refused = base["unknown"], base["refused"]
        self.end = end
        self.delta = (0, 0)
        self.phase = "idle"

    def observe(self, row, begin, end, *, event=None, proof=None):
        """Use headers before sending, body after HOLD, delivered after EOF.

        A control can complete between two reads, before the client verifies
        delivery. Require explicit operator checks at body and settled.
        The latter covers verified delivery, idle engine and valid accounting.
        """
        phase, self.phase = self.phase, "failed"
        require(phase != "failed")
        check(row, self.pid, self.generation, begin, end)
        require(self.end < begin and end - begin < 50_000_000)
        require(row["interval"] == list(self.lease) and row["revision"] == self.revision)
        if row["unknown"] != self.unknown or row["pending"] != 0:
            fault = ValueError("unverified application barrier")
            fault.mismatch = dict(field="accounting", phase=phase, prior=self.unknown,
                                  unknown=row["unknown"], pending=row["pending"],
                                  begin_ns=begin, at_ns=row["at"], end_ns=end)
            raise fault
        require(row["refused"] >= self.refused)
        delta = row["admitted"] - self.admitted, row["completed"] - self.completed
        require(all(a >= b for a, b in zip(delta, self.delta)))
        if phase == "idle":
            require(delta == (0, 0))
            if event == "headers":
                phase = "headers"
            else:
                require(event is None)
        elif phase == "headers":
            require(delta in ((0, 0), (1, 0)))
            if event == "body":
                require(delta == (1, 0) and proof is True)
                phase = "body"
            else:
                require(event is None)
        elif phase in ("body", "finishing"):
            require(delta in ((1, 0), (1, 1)))
            if event == "delivered":
                require(phase == "body")
                delivered(proof)
                phase = "finishing"
            else:
                require(event is None)
            # Either side can finish first. Only the conjunction proves delivery.
            if phase == "finishing" and delta == (1, 1):
                phase = "delivered"
        else:
            require(phase in ("delivered", "settled") and delta == (1, 1))
            if event == "settled":
                require(phase == "delivered" and proof is True)
                phase = "settled"
            else:
                require(event is None)
        self.end, self.refused, self.delta = end, row["refused"], delta
        self.phase = phase
        return phase


class CohortPlan:
    """Validate and freeze the per-client expectations while admission is still open."""

    def __init__(self, plan):
        if type(plan) not in (list, tuple) or not 1 <= len(plan) <= 8:
            raise ValueError("cohort size")
        entries = {}
        required = {"rid", "body_sha256", "prompt_tokens", "completion_tokens",
                    "assignment_match", "answer_correct"}
        for entry in plan:
            if type(entry) is not dict or set(entry) != required:
                raise ValueError("cohort plan")
            rid = entry["rid"]
            if (type(rid) is not str or fullmatch("[0-9a-f]{32}", rid) is None
                    or rid in entries or type(entry["body_sha256"]) is not str
                    or fullmatch("[0-9a-f]{64}", entry["body_sha256"]) is None):
                raise ValueError("cohort identity")
            if (any(type(entry[k]) is not int or entry[k] <= 0
                    for k in ("prompt_tokens", "completion_tokens"))
                    or entry["assignment_match"] is not True
                    or entry["answer_correct"] is not True):
                raise ValueError("invalid cohort expectation")
            entries[rid] = MappingProxyType(dict(entry))
        self.entries = MappingProxyType(entries)


class CohortWitness(ControlWitness):
    """One revision, same-boot client and read3 timestamps in CLOCK_BOOTTIME.

    Counts cannot identify a request. Supply body proof from the same
    RID-bound client after its complete HTTP 100 and verified HOLD.
    """

    def __init__(self, pid, generation, lease, base, begin, end, *, plan, max_lease_ns):
        super().__init__(pid, generation, lease, base, begin, end, max_lease_ns=max_lease_ns)
        self._plan = (plan if type(plan) is CohortPlan else CohortPlan(plan)).entries
        self._bodies = {}
        self._clients = set()

    def pair_outstanding(self, plan, rid):
        """Bound active + queued work before authorizing a body in an isolated pair.

        Snapshot under the witness lock while holding the body handoff. Only a
        prior body can account for engine work. With at most one prior body,
        either delivery signal closes the same slot. This does not authorize
        the next body or replace the fresh registry observation and HOLD.
        """
        require(self.phase in ("headers", "body", "finishing"))
        require(type(plan) is CohortPlan and self._plan is plan.entries and len(self._plan) == 2)
        require(type(rid) is str and rid in self._plan and rid not in self._bodies)
        prior = len(self._bodies)
        outstanding = prior - max(len(self._clients), self.delta[1])
        require(0 <= outstanding <= prior <= 1)
        return outstanding

    def observe(self, row, begin, end, *, event=None, proof=None):
        phase, self.phase = self.phase, "failed"
        require(phase != "failed")
        check(row, self.pid, self.generation, begin, end)
        require(self.end < begin and end - begin < 50_000_000)
        require(row["interval"] == list(self.lease) and row["revision"] == self.revision)
        if row["unknown"] != self.unknown or row["pending"] != 0:
            fault = ValueError("unverified application barrier")
            fault.mismatch = dict(field="accounting", phase=phase, prior=self.unknown,
                                  unknown=row["unknown"], pending=row["pending"],
                                  begin_ns=begin, at_ns=row["at"], end_ns=end)
            raise fault
        require(row["refused"] >= self.refused)
        delta = row["admitted"] - self.admitted, row["completed"] - self.completed
        size = len(self._plan)
        # A completed request must already have been allowed to send its body,
        # even when this sample authorizes the next client.
        require(0 <= delta[0] <= size and 0 <= delta[1] <= len(self._bodies))
        require(all(a >= b for a, b in zip(delta, self.delta)))
        if phase == "idle":
            require(delta == (0, 0))
        if phase == "settled":
            require(event is None and delta == (size, size)
                    and len(self._bodies) == len(self._clients) == size
                    and row["active"] == 0)
        else:
            if event == "headers":
                require(phase == "idle")
                phase = "headers"
            elif event == "body":
                require(phase in ("headers", "body", "finishing"))
                require(type(proof) is dict and proof.get("hold") is True)
                rid = proof.get("rid")
                require(type(rid) is str and rid in self._plan and rid not in self._bodies)
                require(delta[0] >= len(self._bodies) + 1)
                self._bodies[rid] = end
            elif event == "delivered":
                require(phase in ("body", "finishing") and type(proof) is dict)
                rid = proof.get("rid")
                require(type(rid) is str and rid in self._bodies and rid not in self._clients)
                delivered(proof, self._plan[rid])
                require(self._bodies[rid] <= proof["body_ns"] and proof["finish_ns"] <= begin)
                self._clients.add(rid)
            elif event == "settled":
                require(phase == "delivered" and proof is True
                        and len(self._bodies) == len(self._clients) == size
                        and delta == (size, size) and row["active"] == 0)
                phase = "settled"
            else:
                require(event is None)
            if phase != "settled":
                if (len(self._bodies) == len(self._clients) == size
                        and delta == (size, size) and row["active"] == 0):
                    phase = "delivered"
                elif self._clients:
                    phase = "finishing"
                elif self._bodies:
                    phase = "body"
        self.end, self.refused, self.delta = end, row["refused"], delta
        self.phase = phase
        return phase
