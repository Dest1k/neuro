"""Offline cross-check of a four-card worker plan against saved observations.

A consistent recording does not establish physical GPU ownership, validate
proofs or grant inference qualification.
"""
import re
from typing import NamedTuple

if __package__:
    from .fleet_energy import gpu_uuid_key
else:
    from fleet_energy import gpu_uuid_key

__all__ = ["verify_identity"]

_NS_LIMIT = 2**63
_DEVICE_LIMIT = 2**31
_PID_LIMIT = 2**31
_PCI_RE = re.compile(
    r"([0-9a-fA-F]{4}|[0-9a-fA-F]{8}):([0-9a-fA-F]{2}):([0-9a-fA-F]{2})\.([0-7])")
_CLOCK_FIELDS = ("boot_id", "clock_ticks_per_second", "boottime_ns")


def _integer(value, name, low=0, high=_NS_LIMIT):
    if type(value) is not int or not low <= value < high:
        raise ValueError(f"{name} must be an integer in [{low}, {high})")
    return value


def _pci(value):
    match = _PCI_RE.fullmatch(value) if isinstance(value, str) else None
    if match is None:
        raise ValueError("invalid PCI BDF")
    # Numeric comparison treats four- and eight-digit PCI domains alike.
    address = tuple(int(part, 16) for part in match.groups())
    if address[2] > 0x1f:
        raise ValueError("PCI device number is outside BDF range")
    return address


def _report_workers(report):
    if not isinstance(report, dict):
        raise ValueError("report must be a dict")
    devices = report.get("devices")
    if not isinstance(devices, list) or len(devices) != 4:
        raise ValueError("report must contain exactly four devices")
    for device in devices:
        _integer(device, "report device", 0, _DEVICE_LIMIT)
    if len(set(devices)) != 4:
        raise ValueError("report devices must be distinct")
    workers = report.get("workers")
    if not isinstance(workers, dict) or set(workers) != {str(d) for d in devices}:
        raise ValueError("report workers do not match its devices")
    pids = {}
    for device in devices:
        worker = workers[str(device)]
        if not isinstance(worker, dict):
            raise ValueError("worker entry must be a dict")
        pids[device] = _integer(worker.get("pid"), "worker pid", 1, _PID_LIMIT)
    if len(set(pids.values())) != 4:
        raise ValueError("worker pids must be unique")
    return pids


class _Binding(NamedTuple):
    uuid_key: str
    pci: tuple
    pid: int
    start_ticks: int


def _bindings(cards):
    if not isinstance(cards, list) or len(cards) != 4:
        raise ValueError("four cards required")
    result = {}
    for card in cards:
        if not isinstance(card, dict):
            raise ValueError("card must be a dict")
        device = _integer(card.get("device"), "card device", 0, _DEVICE_LIMIT)
        if device in result:
            raise ValueError("duplicate card index")
        result[device] = _Binding(
            gpu_uuid_key(card.get("uuid")), _pci(card.get("pci")),
            _integer(card.get("pid"), "card pid", 1, _PID_LIMIT),
            _integer(card.get("start_ticks"), "start_ticks"))
    return result


def _clock(frame, latest_start):
    if not any(k in frame for k in _CLOCK_FIELDS):
        return None
    boot = frame.get("boot_id")
    if not isinstance(boot, str) or not boot.strip():
        raise ValueError("missing boot ID")
    hz = _integer(frame.get("clock_ticks_per_second"), "clock_ticks_per_second", 1)
    elapsed = _integer(frame.get("boottime_ns"), "boottime_ns")
    # Never infer the producer's tick rate or boot epoch from the verifier.
    if latest_start * 1_000_000_000 > elapsed * hz:
        raise ValueError("process start is after its observation")
    return boot, hz, elapsed


def verify_identity(report, plan, frames, first_ns, last_ns, *, max_gap_ns):
    """Check four stable worker bindings and return the plan's UUID map.

    Each observer frame has a monotonic time_ns and four cards with the
    plan fields device, uuid, pci, pid and start_ticks. Start ticks identify
    a process generation. For a chronology check, supply boot_id,
    clock_ticks_per_second and boottime_ns together on every frame.
    """
    _integer(first_ns, "first_ns")
    _integer(last_ns, "last_ns")
    if first_ns >= last_ns:
        raise ValueError("first_ns must be less than last_ns")
    _integer(max_gap_ns, "max_gap_ns", 1)
    pids = _report_workers(report)
    fixed = _bindings(plan)
    if {d: card.pid for d, card in fixed.items()} != pids:
        raise ValueError("plan does not match report workers")
    if len({c.uuid_key for c in fixed.values()}) != 4 or len({c.pci for c in fixed.values()}) != 4:
        raise ValueError("duplicate UUID or PCI address in plan")
    latest_start = max(card.start_ticks for card in fixed.values())

    if not isinstance(frames, list) or not frames:
        raise ValueError("frames must be a non-empty list")
    previous = previous_clock = None
    observed = False
    for frame in frames:
        if not isinstance(frame, dict):
            raise ValueError("each frame must be a dict")
        stamp = _integer(frame.get("time_ns"), "frame time_ns")
        clock = _clock(frame, latest_start)
        if previous is None:
            if stamp > first_ns:
                raise ValueError("frames do not cover the left boundary")
        else:
            if stamp <= previous:
                raise ValueError("frame times must be strictly increasing")
            if previous < last_ns and stamp > first_ns and stamp - previous > max_gap_ns:
                raise ValueError("frame gap exceeds max_gap_ns")
            if (clock is None) != (previous_clock is None):
                raise ValueError("incomplete boot clock evidence")
            if clock and (clock[:2] != previous_clock[:2] or clock[2] <= previous_clock[2]):
                raise ValueError("boot clock changed or failed to advance")
        if _bindings(frame.get("cards")) != fixed:
            raise ValueError("observer card changed identity")
        observed |= first_ns <= stamp <= last_ns
        previous, previous_clock = stamp, clock

    if previous < last_ns or not observed:
        raise ValueError("missing right boundary or observation inside the window")
    return {entry["device"]: entry["uuid"] for entry in plan}
