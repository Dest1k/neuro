"""LIVE19. The test client calls this after a complete HTTP 100, before the body.

Use the existing serialized RequestGate publisher and an observer opened on
the actual worker output files. No device launch, restart or inference here.
A failed check leaves demand asserted. Do not send, retry or resume on error.
"""
from copy import deepcopy
from time import perf_counter_ns

from bench_resident_loopback import _check_hold_ack, _NIF1_TTL_NS
from drain_observation import checked_read
from fleet_drain import _commands, _read_output, _record_bytes
from fleet_geometry import FleetGeometry


def hold_for_body(gate, observer, frames, outputs, generations, *, deadline_ns, check):
    """Single publisher. Outputs ordered like frame duties, keys '0', '1', ...

    check() must confirm operation, isolation, process identity and hardware
    readiness. Only the operator can supply those checks. Retain the returned
    ticket through confirmed delivery and engine idle. Never fall back to a
    timed HTTP body write.
    """
    observer.arm()
    before = len(frames)
    ticket, = gate.arrive()
    frame = frames[-1]
    keys = list(outputs)
    if (gate.failed or len(frames) != before + 1 or not 1 <= len(keys) <= 4
            or keys != [str(i) for i in range(len(keys))]
            or generations.keys() != outputs.keys() or len(set(generations.values())) != len(keys)
            or frame["sequences"].keys() != outputs.keys()
            or frame["duty"] != [0] * len(keys) or frame["epoch"] != ticket.epoch
            or frame["start_ns"] < ticket.request_in_ns):
        raise ValueError("missing request HOLD")
    original = deepcopy(frame)
    limit = min(deadline_ns, frame["start_ns"] + _NIF1_TTL_NS)
    reads = {}
    observer.wait((limit - perf_counter_ns()) / 1e9, frame["sequences"], reads,
                  return_when_ready=True)
    if reads.keys() != outputs.keys():
        raise TimeoutError("incomplete HOLD observation")
    per_panel = FleetGeometry.select(panel_mode="compact").tiles_per_attempt
    for i, key in enumerate(keys):
        seq = frame["sequences"][key]
        commands = _commands(frames, i, key)
        output = _read_output(outputs[key])
        events, snapshots = _record_bytes(output, commands, generation=generations[key])
        seen, _, _, done, ack = events[seq]
        _check_hold_ack(frame, key, seen, ack)
        checked_read(output, reads[key], seq, max(ack, frame["end_ns"]), limit - 1)
        # A previous cycle's counters persist in a zero-duty heartbeat.
        # Require a completion from the most recent run, including a callback
        # that was in flight at arrival and finished before the ACK.
        last_hold = max((n for n, (_, _, duty) in commands.items()
                         if n < seq and not duty), default=0)
        if (seq - 1 not in commands or not commands[seq - 1][2]
                or not 0 <= ticket.request_in_ns - commands[seq - 1][0] < _NIF1_TTL_NS):
            raise ValueError("no fresh positive grant at arrival")
        previous = max((tiles for n, tiles in snapshots.items() if n < seq), default=0)
        if (not done or snapshots[seq] % per_panel or snapshots[seq] < previous + per_panel
                or not any(last_hold < n < seq for n in events)):
            raise ValueError("no completed compact panel in current run")
        reads[key].update(ack_ns=ack, done_ns=done, tiles=snapshots[seq])
    if check() is not True:
        raise RuntimeError("operator check failed")
    if (gate.failed or len(frames) != before + 1 or frames[-1] is not frame
            or frame != original or perf_counter_ns() >= limit):
        raise TimeoutError("stale request HOLD")
    return ticket, reads
