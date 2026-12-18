"""Private in-memory records for a passive split sample. No I/O transport or reset."""
from dataclasses import dataclass
import os
import time
from uuid import UUID

if __package__:
    from . import nvml_board as n, tp_vram as t
else:
    import nvml_board as n
    import tp_vram as t


@dataclass(frozen=True, repr=False)
class Tag:
    binding: t.Binding
    identity: n.Identity
    wave: int
    phase: str


@dataclass(frozen=True, repr=False)
class _Sample:
    tag: Tag
    source: str
    begin: int
    end: int
    values: tuple


def _validate(tag):
    n._check(type(tag) is Tag and type(tag.identity) is n.Identity
             and type(tag.phase) is str and tag.phase in t._PHASES)
    t._validate(tag.binding)
    t._uint(tag.wave)
    i = tag.identity
    t._uuid(i.boot_id)
    n._check(all(t._uint(ns) > 0 for ns in (i.local_pid_ns, i.host_pid_ns, i.time_ns)))


def _identity(tag, proc, host):
    b, i = tag.binding, tag.identity
    pid, ns = (b.host_pid, i.host_pid_ns) if host else (b.local_pid, i.local_pid_ns)
    target = str(pid) if host else "self"
    n._check(t._uuid(proc.read("sys/kernel/random/boot_id").strip()) == t._uuid(i.boot_id))
    n._check(t._uint(proc.inode("1/ns/pid")) == t._uint(proc.inode("self/ns/pid")) == ns)
    n._check(t._uint(proc.inode("self/ns/time")) == i.time_ns)
    n._check(t._uint(proc.inode(target + "/ns/time")) == i.time_ns)
    n._check(t._uint(proc.inode(target + "/ns/pid")) == i.local_pid_ns)
    inode = t._uint(proc.inode(target))
    n._check(inode == t._uint(proc.inode(str(pid))) > 0)
    n._check(n._start(proc.read(target + "/stat"), pid) == b.start_ticks)
    chain = n._chain(proc.read(target + "/status"))
    n._check(chain[0] == pid and chain[-1] == b.local_pid and all(x > 0 for x in chain))
    n._check((len(chain) > 1) == (host and i.host_pid_ns != i.local_pid_ns))
    return inode, chain


def _window(begin, end, maximum):
    n._check(0 < t._uint(maximum) and 0 <= t._uint(end) - t._uint(begin) <= maximum)


def worker_point(tag, cuda, local_proc, rank, *, max_span_ns,
                 getpid=os.getpid, clock=time.monotonic_ns):
    """Worker only. Host PID is a private plan input, not a local observation."""
    try:
        _validate(tag)
        b = tag.binding
        check = t.Probe(b, cuda, None, rank, max_span_ns=max_span_ns, getpid=getpid)
        start = clock()
        identity = _identity(tag, local_proc, False)
        check._identity()
        stats = t._stats(cuda, b.device)
        check._identity()
        n._check(identity == _identity(tag, local_proc, False))
        end = clock()
        _window(start, end, max_span_ns)
        return _Sample(tag, "torch", start, end, tuple(stats.items()))
    except Exception:
        return None


def torch_public(sample):
    """A valid worker-only result has no board or PID residual fields."""
    try:
        n._check(type(sample) is _Sample and sample.source == "torch")
        _validate(sample.tag)
        n._check(t._uint(sample.begin) <= t._uint(sample.end))
        values = t._worker_values(sample.values)
    except Exception:
        return t._bad("worker_unavailable")
    return dict(ok=True, scope="torch_only", rank=sample.tag.binding.rank,
                wave=sample.tag.wave, phase=sample.tag.phase, reset_wave=None,
                span_ns=sample.end - sample.begin, bytes=values)


def host_point(tag, nvml, host_proc, *, max_span_ns, clock=time.monotonic_ns):
    """Host only. No access to the worker's local procfs is needed."""
    try:
        _validate(tag)
        b = tag.binding
        start = clock()
        identity = _identity(tag, host_proc, True)
        uid = t._uuid(b.gpu_uuid)
        handle = nvml.nvmlDeviceGetHandleByUUID("GPU-" + str(UUID(hex=uid)))
        n._physical(nvml, handle, uid)
        processes = n._processes(nvml, handle)
        m = nvml.nvmlDeviceGetMemoryInfo(handle)
        capacity = tuple(t._uint(v) for v in (m.total, m.used, m.free))
        n._check(0 < processes[b.host_pid] <= sum(processes.values()) <= m.used <= m.total - m.free)
        n._check(processes == n._processes(nvml, handle))
        n._physical(nvml, handle, uid)
        n._check(identity == _identity(tag, host_proc, True))
        end = clock()
        _window(start, end, max_span_ns)
        return _Sample(tag, "host", start, end, (identity, capacity, tuple(sorted(processes.items()))))
    except Exception:
        return None


def join(left, middle, right, *, max_span_ns):
    """Offline only. The bracketing pair must match exactly, with no overlapping calls."""
    try:
        for s in (left, middle, right):
            n._check(type(s) is _Sample and s.source in ("host", "torch"))
            _validate(s.tag)
            _window(s.begin, s.end, max_span_ns)
        n._check(left.tag == middle.tag == right.tag and left.source == right.source != middle.source)
        n._check(left.end < middle.begin and middle.end < right.begin and left.values == right.values)
        _window(left.begin, right.end, max_span_ns)
        host, worker = (left, middle) if left.source == "host" else (middle, left)
        tag, b = worker.tag, worker.tag.binding
        (inode, chain), (total, used, free), procs = host.values
        n._check(t._uint(inode) > 0 and all(t._uint(pid) > 0 for pid in chain))
        n._check(chain[0] == b.host_pid and chain[-1] == b.local_pid)
        n._check((len(chain) > 1) == (tag.identity.host_pid_ns != tag.identity.local_pid_ns))
        rows = [dict(host_pid=p, used_bytes=v, local_pid=b.local_pid, start_ticks=b.start_ticks)
                if p == b.host_pid else dict(host_pid=p, used_bytes=v) for p, v in procs]
        board = dict(full_gpu=True, complete=True, uuid=b.gpu_uuid, clock_domain=b.clock_domain,
                     total_bytes=total, used_bytes=used, free_bytes=free, processes=rows)
        stats = t._account(b, board, t._worker_values(worker.values))
        return t.Point(b, tag.wave, tag.phase, left.begin, right.end, tuple(stats.items()), 0)
    except Exception:
        return t._unknown("unmatched_split")
