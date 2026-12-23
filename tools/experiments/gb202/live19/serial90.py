"""Injectable two-client SERIAL90 sequence. No network, grant or production write."""

from hashlib import sha256
from types import SimpleNamespace


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def two_request_plan():
    return [dict(rid=("01" if index == 0 else "02") * 16,
                 body_sha256=sha256(f"request-{index}".encode()).hexdigest(),
                 prompt_tokens=371, completion_tokens=192,
                 assignment_match=True, answer_correct=True)
            for index in range(2)]


def idle_metrics():
    return SimpleNamespace(running=0, waiting=0, prefill=False, decoding=False,
                           ttft_ms=None, itl_ms=None, kv_fraction=.3)


class SerialControls:
    def __init__(self, phases, slot, admission, gate, *, lease, marker):
        self._phases, self._slot, self._admission, self._gate = phases, slot, admission, gate
        self._lease, self._marker = lease, marker
        self._tickets = []
        self._body_at = {}

    def run_client(self, rid, *, after_100, hold, send_body, response, gateway_first=False):
        ticket = self._gate.arrive()[0]
        token = None
        body_may_be_sent = False
        try:
            token, refusal = self._slot.decide(
                self._admission, lambda: (list(self._lease), b"503"), pending=0,
                match=lambda *args: (self._marker, rid.encode("ascii")),
            )
            require(refusal is None, "control admission refused")
            require(after_100(rid) is True, "incomplete HTTP 100")
            require(hold(rid) is True, "missing HOLD")
            self._phases.step("body", {"rid": rid, "hold": True})
            self._body_at[rid] = self._phases.end
            body_may_be_sent = True
            send_body(rid)
            self._gate.payload(ticket)
            report = response(rid)
            if gateway_first:
                self._admission.finish(token, True)
            self._phases.step("delivered", report)
            if not gateway_first:
                self._admission.finish(token, True)
            self._tickets.append(ticket)
        except BaseException:
            if token is not None and token in self._admission.live:
                self._admission.finish(token, False)
            self._gate.disconnected(ticket)
            if not body_may_be_sent:
                self._gate.end(ticket)
            raise

    def report(self, rid):
        body = self._body_at[rid]
        entry = next(row for row in two_request_plan() if row["rid"] == rid)
        return dict(entry, ok=True, digest_match=True, error_free=True,
                    http_status=200, body_ns=body, headers_ns=body + 1,
                    content_first_ns=body + 2, done_ns=body + 3,
                    eof_ns=body + 4, finish_ns=body + 5)

    def finish_group(self, *, engine_idle, read_metrics):
        self._phases.step()
        require(engine_idle() is True, "engine is not idle")
        self._phases.step("settled", True)
        self._gate.end_group(self._tickets)
        return self._gate.observe(read_metrics, confirmed_idle=True)
