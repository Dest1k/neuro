"""One synchronous sample. Inject an already initialized NVML adapter and procfs.
No automatic NVML initialization, polling, privilege changes, transport or logging.
"""
from dataclasses import dataclass
import os
from pathlib import Path
import time
from uuid import UUID

if __package__:
    from .tp_vram import _uint, _uuid, _validate
else:
    from tp_vram import _uint, _uuid, _validate


class Unavailable(RuntimeError):
    """Fixed public error. Never include a path, PID, UUID or underlying exception."""


def _check(condition):
    if not condition:
        raise Unavailable("board_unavailable")


@dataclass(frozen=True, repr=False)
class Identity:
    """Trusted independent launch pins. Namespace values are Linux inode numbers."""
    boot_id: str
    host_pid_ns: int
    local_pid_ns: int
    time_ns: int


class ProcFS:
    """Linux view rooted at an explicitly supplied, trusted procfs mount."""
    def __init__(self, root):
        self.root = Path(root)
        _check(self.root.is_absolute())

    def read(self, name):
        with (self.root / name).open("rb") as f:
            data = f.read(65537)
        _check(0 < len(data) <= 65536)
        return data

    def inode(self, name):
        return (self.root / name).stat().st_ino


def _chain(data):
    lines = [line for line in data.splitlines() if line.startswith(b"NSpid:")]
    _check(len(lines) == 1)
    parts = lines[0].split()[1:]
    _check(parts and all(p.isdigit() for p in parts))
    return tuple(int(p) for p in parts)


def _start(data, pid):
    # comm can contain spaces, newlines and parentheses. The last ')' ends field 2.
    head, sep, fields = data.rpartition(b") ")
    _check(sep and head.startswith(str(pid).encode("ascii") + b" ("))
    parts = fields.split()
    _check(len(parts) >= 20 and parts[0] not in (b"Z", b"X", b"x") and parts[19].isdigit())
    return int(parts[19])  # field 22, counted from field 3


def _process(b, expected, local, host, getpid):
    _check(type(expected) is Identity and _uint(getpid()) == b.local_pid)
    boot = _uuid(expected.boot_id)
    for tree, pid, ns in ((local, b.local_pid, expected.local_pid_ns),
                          (host, b.host_pid, expected.host_pid_ns)):
        _check(_uuid(tree.read("sys/kernel/random/boot_id").strip()) == boot)
        _check(_uint(tree.inode("1/ns/pid")) == _uint(ns) > 0)
        _check(_uint(tree.inode("self/ns/pid")) == expected.local_pid_ns)
        _check(_uint(tree.inode("self/ns/time")) == _uint(expected.time_ns) > 0)
        # 'self' is resolved by the kernel for the calling process, even on a
        # host procfs bind mount. Never join equal integers from unrelated views.
        _check(_uint(tree.inode("self")) == _uint(tree.inode(str(pid))) > 0)
        _check(_start(tree.read("self/stat"), pid) == b.start_ticks)
    _check(_chain(local.read("self/status")) == (b.local_pid,))
    chain = _chain(host.read("self/status"))
    _check(chain[0] == b.host_pid and chain[-1] == b.local_pid and all(x > 0 for x in chain))
    _check((len(chain) == 1) == (expected.host_pid_ns == expected.local_pid_ns))
    return chain


def _processes(nvml, handle):
    result = {}
    for p in nvml.nvmlDeviceGetComputeRunningProcesses(handle):
        pid = _uint(p.pid)
        _check(pid > 0 and pid not in result)
        result[pid] = _uint(p.usedGpuMemory)
    return result


def _physical(nvml, handle, expected):
    value = nvml.nvmlDeviceGetUUID(handle)
    if type(value) is bytes:
        value = value.decode("ascii")
    _check(type(value) is str and value.startswith("GPU-") and _uuid(value) == expected)
    # Reject any enabled or pending MIG mode, including inability to query it.
    current, pending = nvml.nvmlDeviceGetMigMode(handle)
    _check(_uint(current) == _uint(pending) == 0)
    return value


class BoardReader:
    """Pass this callable to Probe as read_board. Both procfs views are mandatory."""
    def __init__(self, binding, nvml, local_proc, host_proc, identity, *,
                 clock=time.monotonic_ns, getpid=os.getpid):
        self.binding = binding
        self.nvml = nvml
        self.process_args = (binding, identity, local_proc, host_proc, getpid)
        self.clock = clock

    def __call__(self, gpu_uuid):
        try:
            return self._read(gpu_uuid)
        except Exception:
            pass
        raise Unavailable("board_unavailable") from None

    def _read(self, gpu_uuid):
        b, nvml = self.binding, self.nvml
        _validate(b)
        physical = _uuid(gpu_uuid)
        _check(physical == _uuid(b.gpu_uuid))
        initial = _process(*self.process_args)
        handle = nvml.nvmlDeviceGetHandleByUUID("GPU-" + str(UUID(hex=physical)))
        value = _physical(nvml, handle, physical)
        processes = _processes(nvml, handle)
        _check(b.host_pid in processes)
        memory = nvml.nvmlDeviceGetMemoryInfo(handle)
        stamp = _uint(self.clock())
        _check(_processes(nvml, handle) == processes)
        _check(value == _physical(nvml, handle, physical))
        _check(_process(*self.process_args) == initial)
        used, free, total = _uint(memory.used), _uint(memory.free), _uint(memory.total)
        _check(0 < processes[b.host_pid] <= sum(processes.values()) <= used <= total - free)
        rows = []
        for pid, size in processes.items():
            row = dict(host_pid=pid, used_bytes=size)
            if pid == b.host_pid:
                row.update(local_pid=b.local_pid, start_ticks=b.start_ticks)
            rows.append(row)
        return dict(uuid=value, clock_domain=b.clock_domain, sample_ns=stamp,
                    total_bytes=total, used_bytes=used, free_bytes=free,
                    full_gpu=True, complete=True, processes=rows)
