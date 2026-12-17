"""Offline board-power energy summary for one or more GPUs.

All timestamps are integer nanoseconds on the same monotonic clock. Board
power is integrated with the trapezoid rule and linearly interpolated at
both clipped window edges. Temperature and memory peaks use actual samples
inside the closed window, never interpolated values. The result covers all
loads on the GPU, including any concurrent inference.

Invalid evidence raises ValueError. Samples are validated in input order;
they are neither sorted nor modified.
"""
from dataclasses import dataclass
from fractions import Fraction
import re

__all__ = ["gpu_uuid_key", "summarize_energy"]

_NS_LIMIT = 2**63
_BYTES_LIMIT = 2**63
_DEVICE_LIMIT = 2**31
_GPU_UUID = re.compile(r"GPU-[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}")
_TEMP_MIN = -273
_TEMP_MAX = 200


def _integer(value, name, low, high):
    if type(value) is not int or not low <= value < high:
        raise ValueError(f"{name} must be an integer in [{low}, {high})")
    return value


def gpu_uuid_key(value):
    """Validate a full GPU UUID and compare its hex digits case-insensitively."""
    if not isinstance(value, str) or not _GPU_UUID.fullmatch(value):
        raise ValueError("invalid GPU UUID")
    return value.lower()


def _validate_devices(devices):
    if not isinstance(devices, dict) or not devices:
        raise ValueError("devices must be a non-empty dict")
    keys = {}
    for device, card_uuid in devices.items():
        _integer(device, "device index", 0, _DEVICE_LIMIT)
        keys[device] = gpu_uuid_key(card_uuid)
    if len(set(keys.values())) != len(keys):
        raise ValueError("device uuids must be unique")
    return keys


def _power_mw(left, right, stamp):
    """Exact power at stamp on the segment joining two real samples."""
    left_ns, right_ns = left["time_ns"], right["time_ns"]
    left_mw, right_mw = left["power_mw"], right["power_mw"]
    return Fraction(left_mw * (right_ns - stamp) + right_mw * (stamp - left_ns),
                    right_ns - left_ns)


@dataclass
class _Board:
    # Only the two clipped segments can require non-integer endpoints.
    previous: dict | None = None
    twice_area: int = 0
    clipped_area: Fraction = Fraction(0)
    peak_c: int = _TEMP_MIN - 1
    peak_bytes: int = 0

    def add(self, sample, first, last, max_gap):
        stamp = sample["time_ns"]
        left = self.previous
        if left is None:
            if stamp > first:
                raise ValueError("samples do not cover the left boundary")
        else:
            if sample["total_bytes"] != left["total_bytes"]:
                raise ValueError("total_bytes changed within a device")
            start = left["time_ns"]
            if stamp <= start:
                raise ValueError("sample times must be strictly increasing per device")
            lo, hi = max(start, first), min(stamp, last)
            if lo < hi:
                if stamp - start > max_gap:
                    raise ValueError("sample gap exceeds max_gap_ns")
                if start == lo and stamp == hi:
                    self.twice_area += (left["power_mw"] + sample["power_mw"]) * (hi - lo)
                else:
                    ends = _power_mw(left, sample, lo) + _power_mw(left, sample, hi)
                    self.clipped_area += ends * (hi - lo) / 2

        if first <= stamp <= last:
            self.peak_c = max(self.peak_c, sample["temp_c"])
            self.peak_bytes = max(self.peak_bytes, sample["used_bytes"])
        self.previous = sample


def summarize_energy(samples, devices, first_ns, last_ns, *, max_gap_ns):
    """Summarize board energy over [first_ns, last_ns].

    ``devices`` maps integer GPU indices to unique GPU UUIDs. Each
    sample must carry the same full UUID (hex case may differ). Matching two
    indices to the same UUID, even with different hex case, is invalid.
    For each device, times must increase strictly in input order and
    total_bytes must stay constant. Samples must bracket the window and
    include at least one real observation inside its closed bounds. Each
    sample gap overlapping the window must be at most max_gap_ns.

    Energy is stored in joules; mean power is joules divided by the full
    window duration. ``per_device`` is keyed by ``str(device)`` for JSON
    compatibility and includes the device UUID and constant total capacity.
    """
    _integer(first_ns, "first_ns", 0, _NS_LIMIT)
    _integer(last_ns, "last_ns", 0, _NS_LIMIT)
    if first_ns >= last_ns:
        raise ValueError("first_ns must be less than last_ns")
    _integer(max_gap_ns, "max_gap_ns", 1, _NS_LIMIT)
    uuid_keys = _validate_devices(devices)
    if not isinstance(samples, list):
        raise ValueError("samples must be a list")

    required = {"device", "uuid", "time_ns", "power_mw", "temp_c",
                "used_bytes", "total_bytes"}
    boards = {device: _Board() for device in devices}
    for sample in samples:
        if not isinstance(sample, dict) or not required <= sample.keys():
            raise ValueError("each sample must be a dict with all energy fields")
        device = _integer(sample["device"], "sample device", 0, _DEVICE_LIMIT)
        if device not in devices:
            raise ValueError("sample device is not in the device map")
        if gpu_uuid_key(sample["uuid"]) != uuid_keys[device]:
            raise ValueError("sample uuid does not match the device map")
        _integer(sample["time_ns"], "time_ns", 0, _NS_LIMIT)
        _integer(sample["power_mw"], "power_mw", 0, _NS_LIMIT)
        temp = sample["temp_c"]
        if type(temp) is not int or not _TEMP_MIN <= temp <= _TEMP_MAX:
            raise ValueError(f"temp_c must be an integer in [{_TEMP_MIN}, {_TEMP_MAX}]")
        used = _integer(sample["used_bytes"], "used_bytes", 0, _BYTES_LIMIT)
        total = _integer(sample["total_bytes"], "total_bytes", 1, _BYTES_LIMIT)
        if used > total:
            raise ValueError("used_bytes exceeds total_bytes")
        boards[device].add(sample, first_ns, last_ns, max_gap_ns)

    window_ns = last_ns - first_ns
    per_device = {}
    total_mw_ns = Fraction(0)
    for device, board in boards.items():
        if board.previous is None or board.previous["time_ns"] < last_ns:
            raise ValueError("missing device or right boundary")
        if board.peak_c < _TEMP_MIN:
            raise ValueError("no real sample inside the window")
        energy_mw_ns = Fraction(board.twice_area, 2) + board.clipped_area
        total_mw_ns += energy_mw_ns
        per_device[str(device)] = dict(
            uuid=devices[device],
            energy_j=float(energy_mw_ns / 10**12),
            mean_power_w=float(energy_mw_ns / (window_ns * 1000)),
            peak_temp_c=board.peak_c,
            peak_used_bytes=board.peak_bytes,
            total_bytes=board.previous["total_bytes"],
        )

    return dict(first_ns=first_ns, last_ns=last_ns, window_ns=window_ns,
                per_device=per_device,
                total_energy_j=float(total_mw_ns / 10**12),
                mean_power_w=float(total_mw_ns / (window_ns * 1000)))
