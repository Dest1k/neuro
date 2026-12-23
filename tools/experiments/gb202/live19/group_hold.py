"""CPU qualification of the GPU0 body fence for one serialized publisher.

Use a separate After100 with this callable for each body. Retain the tickets
until every delivery and engine idle. The caller owns authorization, deadlines,
the send lock and failure recovery. This module cannot grant or resume work.
"""
from copy import deepcopy
from time import perf_counter_ns

from bench_resident_loopback import _NIF1_TTL_NS, _check_hold_ack
from client_hold import hold_for_body
from drain_observation import checked_read
from fleet_drain import _commands, _read_output, _record_bytes
from gpu0_bridge import boot
from hold_suffix import check_suffix


class GroupHold:
    def __init__(self, count):
        if type(count) is not int or not 1 <= count <= 8:
            raise ValueError("invalid cohort size")
        self.remaining = count
        self.failed = False
        self.first = None
        self.tickets = ()
        self.exchanging = False
        self._serial_phases = None

    def exchange(self, phases, bridge, rid, body, *, t100, until, write, response):
        """One serial client, called only after its complete HTTP 100.

        The caller owns a single publisher and the authenticated RID/body.
        bridge.check must revalidate that binding and the operator protections.
        write is a bounded single write, response returns the report after EOF.
        Gateway completion is independent. Leave every ticket for common idle.
        """
        if self.failed or self.exchanging or bridge.hold is not self or bridge.used:
            raise RuntimeError("invalid serial handoff")
        self.exchanging = True
        gate = bridge.args[0]
        attempted = False
        try:
            if not self.tickets:
                self._serial_phases = phases
            elif phases is not self._serial_phases:
                raise ValueError("changed delivery witness")
            if type(body) is not bytes or not body or bridge(t100, until) is not True:
                raise ValueError("unconfirmed body")
            with phases.lock:
                phases.step("body", {"rid": rid, "hold": True})
                if bridge.check() is not True:
                    raise RuntimeError("revoked before write")
                gate.check_group(self.tickets)
                if not bridge.current(perf_counter_ns(), boot()):
                    raise RuntimeError("stale HOLD before write")
                attempted = True
                sent = write(body)
                if type(sent) is not int or sent != len(body):
                    raise RuntimeError("incomplete body write")
            report = response()
            if type(report) is not dict or report.get("rid") != rid:
                raise ValueError("wrong client report")
            phases.step("delivered", report)
            # Only the verified report proves content. A write proves none.
            gate.payload(bridge.ticket)
            return report
        except BaseException:
            self.failed = True
            if attempted:
                gate.disconnected(bridge.ticket)
            raise
        finally:
            self.exchanging = False

    def close_serial(self):
        """Close both delivered tickets. Return the version for the next positive write.

        The publisher must still perform a fresh idle observation and compare
        (epoch, revision) inside its locked callback before resuming.
        """
        phases = self._serial_phases
        if (self.failed or self.exchanging or phases is None or self.remaining
                or len(self.tickets) != 2):
            raise ValueError("incomplete serial pair")
        gate = self.source[0]
        with phases.lock:
            if phases.phase != "settled":
                raise ValueError("delivery and idle required")
            with gate._lock:
                if gate._pending or gate._epoch != self.epoch:
                    raise ValueError("unconfirmed or changed demand")
                expected = self.epoch, gate._revision + len(self.tickets)
            gate.end_group(self.tickets)
            with gate._lock:
                if gate.failed or (gate._epoch, gate._revision) != expected:
                    raise ValueError("changed request group")
        return expected

    def __call__(self, gate, observer, frames, outputs, generations, *, deadline_ns, check):
        if self.failed or not self.remaining:
            raise RuntimeError("spent cohort")
        self.failed = True
        if gate.failed or list(outputs) != ["0"] or list(generations) != ["0"]:
            raise ValueError("expected a live GPU0 publisher")
        identity = (outputs["0"], generations["0"])
        if self.first is None:
            ticket, reads = hold_for_body(gate, observer, frames, outputs, generations,
                                          deadline_ns=deadline_ns, check=check)
            self.source = gate, observer, frames
            self.identity = identity
            self.first = len(frames) - 1
            self.initial = deepcopy(reads["0"])
        else:
            if (self.identity != identity or any(a is not b for a, b in
                    zip(self.source, (gate, observer, frames), strict=True))
                    or frames[self.first:self.end] != self.prefix):
                raise ValueError("changed worker or prior HOLD")
            # A disconnect already published zero. Do not spend another
            # command or wait for its ACK when the first client is lost.
            gate.check_group(self.tickets)
            observer.arm()
            before = len(frames)
            ticket, = gate.arrive()
            frame = frames[-1]
            if (gate.failed or len(frames) != before + 1 or ticket.epoch != self.epoch + 1
                    or frame["epoch"] != ticket.epoch or frame["duty"] != [0]
                    or frame["start_ns"] < ticket.request_in_ns
                    or any(f["epoch"] not in (None, self.epoch) for f in frames[self.end:before])):
                raise ValueError("unexpected cohort publication")
            locked = deepcopy(frames[self.first:])
            limit = min(deadline_ns, frame["start_ns"] + _NIF1_TTL_NS)
            reads = {}
            observer.wait((limit - perf_counter_ns()) / 1e9, frame["sequences"], reads,
                          return_when_ready=True)
            if reads.keys() != outputs.keys():
                raise TimeoutError("missing cohort ACK")
            commands = _commands(frames, 0, "0")
            output = _read_output(identity[0])
            events, snapshots = _record_bytes(output, commands, generation=identity[1])
            first = locked[0]["sequences"]["0"]
            last = frame["sequences"]["0"]
            check_suffix(commands, snapshots, first, last, self.initial["tiles"])
            checked_read(output, self.initial, first, self.initial["ack_ns"], limit - 1)
            for previous, current in zip(locked, locked[1:]):
                if current["start_ns"] - previous["start_ns"] >= _NIF1_TTL_NS:
                    raise TimeoutError("gap in HOLD evidence")
            for item in locked:
                seq = item["sequences"]["0"]
                seen, _, _, done, ack = events[seq]
                _check_hold_ack(item, "0", seen, ack)
            checked_read(output, reads["0"], last, max(ack, frame["end_ns"]), limit - 1)
            reads["0"].update(ack_ns=ack, done_ns=done, tiles=snapshots[last])
            if (check() is not True or gate.failed or frames[-1] is not frame
                    or frames[self.first:] != locked or perf_counter_ns() >= limit):
                raise RuntimeError("unverified cohort HOLD")
        if outputs != {"0": identity[0]} or generations != {"0": identity[1]}:
            raise ValueError("worker changed during HOLD")
        # A premature end at zero duty leaves no trace in the frame history.
        self.tickets += (ticket,)
        gate.check_group(self.tickets)
        self.end = len(frames)
        self.prefix = deepcopy(frames[self.first:])
        self.epoch = ticket.epoch
        self.remaining -= 1
        self.failed = False
        return ticket, reads
