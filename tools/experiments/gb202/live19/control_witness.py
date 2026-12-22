"""Application witness for one serialized maintenance control or planned cohort.

Use the same lock for sampling and advancing phases. Caller independently
verifies the live marker, worker, transport, engine and receipt. No GPU grant.
"""

from re import fullmatch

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
    def __init__(self, pid, generation, lease, base, begin, end):
        check(base, pid, generation, begin, end)
        require(type(pid) is int and pid > 1 and type(generation) is str)
        require(len(generation) == 32 and all(c in "0123456789abcdef" for c in generation))
        require(end - begin < 50_000_000 and base["revision"] > 0)
        require(type(lease) is tuple and len(lease) == 2 and base["interval"] == list(lease))
        require(all(type(x) is int and x > 0 for x in lease))
        require(base["active"] == base["pending"] == 0)
        require(0 < lease[1] - lease[0] <= 125_000_000_000)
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


class CohortWitness(ControlWitness):
    """Track a preplanned group under one revision without changing the single-client path."""

    def __init__(self, pid, generation, lease, base, begin, end, *, plan):
        super().__init__(pid, generation, lease, base, begin, end)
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
            if (any(type(entry[k]) is not int or entry[k] < 0
                    for k in ("prompt_tokens", "completion_tokens"))
                    or entry["assignment_match"] is not True
                    or entry["answer_correct"] is not True):
                raise ValueError("invalid cohort expectation")
            entries[rid] = dict(entry)
        self._plan = entries
        self._bodies = set()
        self._clients = set()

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
        require(0 <= delta[0] <= size and 0 <= delta[1] <= size)
        require(all(a >= b for a, b in zip(delta, self.delta)))
        if phase == "settled":
            require(event is None and delta == (size, size)
                    and len(self._bodies) == len(self._clients) == size
                    and row["active"] == 0)
        else:
            if event == "headers":
                require(phase == "idle" and delta == (0, 0))
                phase = "headers"
            elif event == "body":
                require(phase in ("headers", "body", "finishing"))
                require(type(proof) is dict and proof.get("hold") is True)
                rid = proof.get("rid")
                require(rid in self._plan and rid not in self._bodies)
                require(delta[0] >= len(self._bodies) + 1)
                self._bodies.add(rid)
            elif event == "delivered":
                require(phase in ("body", "finishing") and type(proof) is dict)
                rid = proof.get("rid")
                require(rid in self._bodies and rid not in self._clients)
                delivered(proof, self._plan[rid])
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
