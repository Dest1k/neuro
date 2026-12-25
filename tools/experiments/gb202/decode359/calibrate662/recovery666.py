"""One Linux CPU exercise. Run from a single-threaded test process."""
import fcntl
import os
from pathlib import Path
import select
from tempfile import TemporaryDirectory

CASES = ("before_hold", "after_hold", "unknown", "after_exit", "fault",
         "deadline", "foreign", "clean", "deadline_unknown", "fault_unknown")


def _author(case, send, wake):
    # A separate open in each process gives the two locks distinct owners.
    with open("ready", "rb") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if Path("fenced").exists():
            return
        os.link("ready", "closed")
        if case == "before_hold":
            os._exit(23)
        os.link("ready", "hold")
        if case == "after_hold":
            os._exit(23)
        if case == "foreign":
            os.unlink("hold")
            Path("hold").write_text("unrelated")
        if case in ("unknown", "after_exit", "clean", "deadline_unknown", "fault_unknown"):
            os.link("ready", "intent")
            if case == "unknown":
                os._exit(23)
            if case in ("after_exit", "clean"):
                os.link("ready", "exited")
            if case == "after_exit":
                os._exit(23)
    if not case.startswith("deadline"):
        os.write(send, b"F" if case.startswith("fault") else b"D")
    # Keep the pipe writer alive through timeout or explicit handoff.
    # No operation can follow this wait.
    os.read(wake, 1)


def _standby(recv, wake, timeout):
    with open("ready", "xb") as lock:
        owner = os.fstat(lock.fileno())
        os.write(wake, b"R")
        event = os.read(recv, 1) if select.select([recv], [], [], timeout)[0] else None
        cause = {None: "deadline", b"": "eof", b"F": "fault", b"D": "done"}[event]
        fcntl.flock(lock, fcntl.LOCK_EX)
        Path("fenced").touch(exist_ok=False)
        present = {name for name in ("closed", "hold", "intent", "exited") if os.path.lexists(name)}
        if any(not os.path.samestat(owner, os.lstat(name)) for name in present | {"ready"}):
            status = "foreign"
        elif ("intent" in present) != ("exited" in present):
            status = "unknown"
        else:
            for name in ("closed", "hold"):
                if name in present:
                    os.unlink(name)
            status = "returned"
        Path("outcome").write_text(" ".join([cause, status, *sorted(present)]))


def _child(root, task, close, *args):
    pid = os.fork()
    if pid == 0:
        try:
            os.chdir(root)
            for fd in close:
                os.close(fd)
            task(*args)
        except BaseException:
            os._exit(1)
        os._exit(0)
    return pid


def exercise(case):
    """The only input is a fixed case name. No production paths or commands."""
    if case not in CASES:
        raise ValueError("unknown fixture")
    with TemporaryDirectory() as name:
        root = Path(name)
        (root / "C").write_text("loaded")
        recv, send = os.pipe()
        wake, notify = os.pipe()
        standby = _child(root, _standby, (send, wake), recv, notify,
                         0.25 if case.startswith("deadline") else 3.0)
        os.close(recv)
        os.close(notify)
        author = None
        try:
            if os.read(wake, 1) != b"R" or not (root / "ready").is_file():
                raise RuntimeError("standby unavailable")
            author = _child(root, _author, (), case, send, wake)
        finally:
            os.close(send)
            os.close(wake)
            standby_exit = os.waitstatus_to_exitcode(os.waitpid(standby, 0)[1])
            if author is not None:
                author_exit = os.waitstatus_to_exitcode(os.waitpid(author, 0)[1])
        if standby_exit or author_exit not in (0, 23):
            raise RuntimeError("fixture failed")
        cause, status, *seen = (root / "outcome").read_text().split()
        remaining = {k: (root / k).read_text() for k in ("closed", "hold") if (root / k).exists()}
        return dict(cause=cause, status=status, seen=set(seen), remaining=remaining,
                    crashed=author_exit == 23, fenced=(root / "fenced").is_file(),
                    baseline=(root / "C").read_text())
