"""Isolated direct free-VRAM read with per-call timing and freshness checks."""
import ctypes as C
from time import monotonic_ns

GAP_NS = 250_000_000


class _Mem2(C.Structure):
    _fields_ = [("version", C.c_uint)] + [(n, C.c_uint64)
                for n in ("total", "reserved", "free", "used")]


def require(condition, message):
    if not condition:
        raise ValueError(message)


def read_free(index, poll, fn, clock=monotonic_ns):
    version = (2 << 24) | C.sizeof(_Mem2)
    require(C.sizeof(_Mem2) == 40 and _Mem2.free.offset == 24, "memory layout")
    memory = _Mem2(version=version)
    device = C.c_void_p(index + 1)
    begin = clock()
    try:
        rc = poll.call("nvmlDeviceGetMemoryInfo_v2", index, fn, (device, C.byref(memory)))
    finally:
        end = clock()
    require(rc == 0 and memory.version == version, "memory query")
    require(memory.total == memory.free + memory.used + memory.reserved,
            "memory identity")
    require(0 < memory.total and 0 < memory.reserved < memory.total,
            "memory reserve")
    require(max(memory.used, memory.free) <= memory.total, "memory range")
    return {
        "index": index,
        "free_bytes": memory.free,
        "reserved_bytes": memory.reserved,
        "total_bytes": memory.total,
        "begin_ns": begin,
        "end_ns": end,
    }


def require_fresh(previous, sample):
    begin, end = sample["begin_ns"], sample["end_ns"]
    require(type(begin) is int and type(end) is int and 0 <= begin <= end,
            "sample time")
    require(end - begin <= GAP_NS, "slow memory query")
    if previous is not None:
        require(begin > previous["end_ns"], "sample overlap")
        require(end - previous["begin_ns"] <= GAP_NS, "stale memory sample")
    return sample
