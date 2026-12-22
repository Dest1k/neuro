"""Application witness for one serialized maintenance control after drain.

Use the same lock for sampling and advancing phases. Caller independently
verifies the live marker, worker, transport, engine and receipt. No GPU grant.
"""

from gateway_witness3 import check, require


def delivered(result):
    """Call with the operator's measurements for the same, fixed client payload."""
    require(type(result) is dict)
    require(result.get("ok") is True and result.get("digest_match") is True)
    require(result.get("http_status") == 200 and result.get("error_free") is True)
    require(all(type(result.get(k)) is int for k in ("http_status", "prompt_tokens", "completion_tokens")))
    require((result.get("prompt_tokens"), result.get("completion_tokens")) == (371, 64))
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
