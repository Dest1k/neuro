# SPDX-License-Identifier: MIT
"""One isolated BURST137 or CUT138 pair under SCALE26. No admission or retry."""
from hashlib import sha256
import os
from pathlib import Path
import re
import selectors
import signal
import stat
import subprocess
import sys
import threading
from time import monotonic_ns

from bct_identity import Trial
from observer import ExitBarrier

FILES = {
    "burst137": (7443216, "354863491ada8aa8ef0f1cc28223d50bde9d7e65a0017eb1385dbb380a26934d"),
    "parent.py": (2346, "3341c51d570095545de97afcd7742b9223e0867d00292ea7c8ca3585af03266f"),
    "verify.py": (10288, "244b7eb4fad7669d56757fe50e0a26e45480dc27dc21f22aecdc01ed32dffb4d"),
}
CUT_FILES = {
    "cut138": (7443296, "982a1e047fd34230ad9557bb5885d1cd3b71a9407875128176c0b61047a1a20f"),
    "parent.py": (2747, "a8bf078bf35a021512dbdc4cdecafd7cdfa58f6fad712a88003dd04fedc7dfb4"),
    "verify.py": (10002, "262f1f32e9b003b47806266ff967045a297cc965e64995367c024c27c4497cb5"),
}
JOURNALS = ("template", "first", "second")


def need(ok, message):
    if not ok:
        raise RuntimeError(message)


def directory(path, uid, gid, mode):
    st = path.lstat()
    need(path.is_absolute() and path.resolve(strict=True) == path and
         st.st_mode == stat.S_IFDIR | mode and (st.st_uid, st.st_gid) == (uid, gid),
         "unexpected directory")


def data(path, uid, gid, mode, limit):
    st = path.lstat()
    need(st.st_mode == stat.S_IFREG | mode and st.st_nlink == 1 and
         (st.st_uid, st.st_gid) == (uid, gid) and st.st_size <= limit, "file identity")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        need(os.path.samestat(st, os.fstat(fd)), "file changed")
        raw = stream.read(limit + 1)
    need(len(raw) == st.st_size and os.path.samestat(st, path.lstat()), "capture changed")
    return raw


def variant(prefix):
    if prefix is None:
        return "burst137", FILES
    need(type(prefix) is int and prefix in (1, 15), "cut prefix")
    return "cut138", CUT_FILES


def verify_kit(kit, uid, *, prefix=None):
    binary, files = variant(prefix)
    directory(kit, 0, uid, 0o550)
    need(set(os.listdir(kit)) == set(files), "kit inventory")
    for name, (size, pin) in files.items():
        raw = data(kit / name, 0, uid, 0o550 if name == binary else 0o440, size)
        need(len(raw) == size and sha256(raw).hexdigest() == pin, "kit contents")
        if name == "verify.py":
            verifier = {"__name__": binary + "_validator"}
            exec(compile(raw, name, "exec"), verifier)
    return verifier["check"]


def capture(scratch, uid, result):
    directory(scratch, uid, uid, 0o700)
    pair = scratch / "pair"
    need(os.listdir(scratch) == ["pair"], "output layout")
    directory(pair, uid, uid, 0o700)
    names = set(os.listdir(pair))
    full = set(JOURNALS) | {k + ".lock" for k in JOURNALS}
    # A lost race in the first arm retires before the second ledger opens.
    # Its copied checkpoint is still the template, without a lock file.
    early = result["rc"] == 3 and names == full - {"second.lock"}
    need(names == full or early, "journal inventory")
    result["journals"] = {}
    result["locks"] = []
    for name in JOURNALS:
        if name + ".lock" in names:
            data(pair / (name + ".lock"), uid, uid, 0o600, 0)
            result["locks"].append(name + ".lock")
        raw = data(pair / name, uid, uid, 0o600, 4096)
        need(44 <= len(raw) and raw[:8] == b"NMLEDG01" and
             int.from_bytes(raw[8:12], "little") == len(raw) - 44, "journal frame")
        result["journals"][name] = raw.hex()
    if early:
        need(result["journals"]["template"] == result["journals"]["second"],
             "unlocked second journal was changed")


def empty(pid):
    try:
        os.killpg(pid, 0)
    except ProcessLookupError:
        return True
    return False


def collect(proc, check, out, err):
    # Bound memory even on a broken child. Do not pipe stderr to the report.
    with selectors.DefaultSelector() as selector:
        selector.register(proc.stdout, selectors.EVENT_READ, (out, 8192))
        selector.register(proc.stderr, selectors.EVENT_READ, (err, 4096))
        while selector.get_map() or proc.poll() is None:
            check()
            for key, _ in selector.select(.005):
                buf, limit = key.data
                block = os.read(key.fd, limit + 1 - len(buf))
                if not block:
                    selector.unregister(key.fileobj)
                else:
                    buf.extend(block)
                    need(len(buf) <= limit, "child output exceeded limit")
    check()
    return proc.returncode


def run(kit, scratch, widths, uuid, uid, monitor, protect, deadline_ns, *, current, prefix=None):
    """Deadline uses CLOCK_MONOTONIC. Only current() runs inside the board lock.

    Return local evidence for the operator. rc=3 is an inconclusive trial, never
    a successful comparison. Failures carry .evidence for the recovery path.
    """
    result = dict(status="failed", launched=False, released=False, group_empty=False)
    proc = trial = barrier = None
    lock = threading.Lock()
    cancelled = threading.Event()
    out, err = bytearray(), bytearray()

    def active():
        need(not cancelled.is_set() and current() is True and monotonic_ns() < deadline_ns,
             "revoked or expired")
        return True

    def protected():
        need(protect() is True and monotonic_ns() < deadline_ns, "protection or deadline")

    def spawn():
        nonlocal proc, trial
        with lock:
            need(proc is None and active(), "duplicate launch")
            result["start_ns"] = monotonic_ns()
            with barrier.child:
                proc = subprocess.Popen(args, cwd=kit, stdin=subprocess.DEVNULL,
                                        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                        user=uid, group=uid, extra_groups=[], env=env,
                                        start_new_session=True, umask=0o077, pass_fds=(fd,))
            result.update(launched=True, ppid=proc.pid)
            trial = Trial(proc.pid, uid, image, sys.executable, cgroup)
            result["parent_birth"] = trial.parent.birth
            need(os.getpgid(proc.pid) == proc.pid and active(), "supervisor identity")
            return trial, barrier

    try:
        need(__debug__ and sys.flags.isolated and sys.flags.no_site and
             sys.flags.dont_write_bytecode and os.getuid() == os.geteuid() == 0,
             "isolated operator required")
        need(type(uid) is int and uid > 0 and type(deadline_ns) is int and
             type(uuid) is str and re.fullmatch(r"GPU-[a-fA-F0-9]{8}(?:-[a-fA-F0-9]{4}){3}-[a-fA-F0-9]{12}", uuid),
             "invalid device or identity")
        binary, files = variant(prefix)
        need(type(widths) in (tuple, list) and all(type(w) is int for w in widths), "width order")
        widths = tuple(widths)
        if prefix is None:
            need(widths in ((1, 2), (2, 1), (1, 4), (4, 1), (1, 8), (8, 1), (1, 16), (16, 1)),
                 "width order")
            mode, params = "--isolated-pair", widths
            trace_args = dict(widths=widths)
        else:
            need(widths == (2, 16), "cut width order")
            mode, params = "--isolated-cut", (widths[1], prefix)
            trace_args = dict(width=widths[1], prefix=prefix)
            result["prefix"] = prefix
        result["widths"] = list(widths)
        protected()
        kit, scratch = Path(kit), Path(scratch)
        check = verify_kit(kit, uid, prefix=prefix)
        directory(scratch, uid, uid, 0o700)
        need(not os.listdir(scratch), "work directory already used")
        image = kit / binary
        cgroup = Path("/proc/self/cgroup").read_bytes()
        barrier = ExitBarrier()
        fd = barrier.child.fileno()
        need(fd >= 3, "exit channel")
        args = [sys.executable, "-IBS", str(kit / "parent.py"), mode,
                str(image), files[binary][1], str(scratch / "pair"), *map(str, params)]
        env = dict(PATH="/usr/bin:/bin", LC_ALL="C.UTF-8", HOME=str(scratch),
                   CUDA_CACHE_DISABLE="1", CUDA_DEVICE_ORDER="PCI_BUS_ID",
                   CUDA_VISIBLE_DEVICES=uuid, NEURO_BC_EXIT_FD=str(fd))
        protected()
        need(monitor.launch_worker(spawn, deadline_ns, active) is True, "worker not bound")
        rc = collect(proc, protected, out, err)
        result.update(rc=rc, end_ns=monotonic_ns(), group_empty=empty(proc.pid),
                      out=sha256(out).hexdigest(), err=sha256(err).hexdigest())
        state = monitor.worker_state()
        rows = monitor.worker_contexts()
        need(0 < sum(map(len, rows)) <= 500000, "context recording")
        result.update(hardware=state, ctx=b"".join(rows).decode("ascii"))
        barrier.require_release()
        need(state["absent"] and state["released"] and monitor.worker_gone() and
             trial.worker is not None and trial.absent and state["pid"] == trial.worker.pid and
             trial.observed == state["observed"] >= 2 and trial.worker.exited() and
             trial.parent.exited() and result["group_empty"], "unconfirmed exit")
        result.update(released=True, pid=trial.worker.pid, birth=trial.worker.birth,
                      observed=trial.observed)
        capture(scratch, uid, result)
        verify_kit(kit, uid, prefix=prefix)
        need(not err and rc in (0, 3) and bool(out) == (rc == 0), "worker status")
        result.update(raw=out.decode("ascii"), report=None)
        if rc == 0:
            report = check(bytes(out), pid=trial.worker.pid, contexts=rows,
                           start_ns=result["start_ns"], end_ns=result["end_ns"], **trace_args)
            need(report["backend"] == "sm120" and all(
                report[name]["held"]["count"] >= 2 and report[name]["width"] == width
                for name, width in zip(("first", "second"), widths)), "inconsistent trace")
            if prefix is not None:
                for name, width, done in (("first", 2, 1), ("second", 16, prefix)):
                    need(report[name]["prefix"] == done and report[name]["cancelled"] == width - done,
                         "inconsistent cut")
            trial.finish(rc, True, True, True)
            result["report"] = report
        else:
            # Lost the synthetic cut race, but all four cards and both
            # process exits were observed. Close identities without passing
            # a fabricated zero status to Trial.finish.
            trial.closed = True
            trial.worker.close()
            trial.parent.close()
        protected()
        result["status"] = "ok" if rc == 0 else "inconclusive"
        return result
    except BaseException as exc:
        result.update(error=type(exc).__name__, out=sha256(out).hexdigest(), err=sha256(err).hexdigest())
        schema = b"burst137" if prefix is None else b"cut138"
        if out and len(out) <= 8192 and out.startswith(b'{"schema":"neuro.' + schema + b'.v1"'):
            result["raw"] = out.decode("ascii", "replace")
        if trial is not None and trial.worker is not None:
            result.update(pid=trial.worker.pid, birth=trial.worker.birth, observed=trial.observed)
        failure = RuntimeError("offline burst failed")
        failure.evidence = result
        raise failure from exc
    finally:
        cancelled.set()
        with lock:
            if barrier is not None:
                barrier.close()
            if proc is not None:
                try:
                    if proc.poll() is None and os.getpgid(proc.pid) == proc.pid:
                        os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                try:
                    result["rc"] = proc.wait(timeout=1)
                    result["group_empty"] = empty(proc.pid)
                except subprocess.TimeoutExpired:
                    result["group_empty"] = False
                proc.stdout.close()
                proc.stderr.close()
            if trial is not None and not trial.closed:
                trial.parent.close()
                if trial.worker is not None:
                    trial.worker.close()
