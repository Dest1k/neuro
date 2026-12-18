"""Offline GB202 experiment. Read the exit status of one already bound Linux child.

The controller owns both the Popen and its one and only wait. The live
binding, independent observer, deadline enforcement during cleanup and
return of resources belong to the caller. This function issues no credit.
"""

import os
import select
import subprocess
import time


def wait_bound(process, identity, gate, start_ns):
    """Return a real exit code or negative signal. Missing status is an error.

    Never use a competing Popen.poll(), wait(), communicate() or a SIGCHLD
    reaper. Do not retry with a PID lookup or fall back to Popen.wait().
    The observer retains its own handle and does not reap the worker.
    """
    if not (
        gate.bound is True
        and gate.released is True
        and gate.finished is False
        and gate.proc is process
        and identity.pid == process.pid
        and process.returncode is None
        and type(start_ns) is int
    ):
        raise RuntimeError("unbound exit")
    fd = identity.pfd

    def pinned():
        current = os.fstat(fd)
        if (current.st_dev, current.st_ino) != gate.pin.pidfd or not os.path.samestat(
            current, os.fstat(gate.fd)
        ):
            raise RuntimeError("pidfd changed")

    pinned()
    stop = start_ns + 7_300_000_000
    poller = select.poll()
    poller.register(fd, select.POLLIN)
    remaining = stop - time.monotonic_ns()
    if remaining <= 0 or not poller.poll((remaining + 999_999) // 1_000_000):
        raise subprocess.TimeoutExpired(process.args, 7.30)
    pinned()
    if not identity.exited():
        raise RuntimeError("pidfd not ready")

    # Readiness is distinct from ownership of the exit status. In particular
    # ECHILD here must escape without recording even an apparent zero.
    row = os.waitid(os.P_PIDFD, fd, os.WEXITED | os.WNOHANG)
    if (
        row is None
        or row.si_pid != process.pid
        or row.si_code not in (os.CLD_EXITED, os.CLD_KILLED, os.CLD_DUMPED)
    ):
        raise RuntimeError("no child status")
    normal = row.si_code == os.CLD_EXITED
    if (
        process.returncode is not None
        or type(row.si_status) is not int
        or not (0 <= row.si_status <= 255 if normal else 1 <= row.si_status <= 64)
    ):
        raise RuntimeError("exit disagreement")
    rc = row.si_status if normal else -row.si_status
    # waitid already reaped the child. Keep the Popen synchronized even
    # when the following evidence checks fail. Its cached value is not proof.
    process.returncode = rc
    pinned()
    if not identity.exited() or time.monotonic_ns() >= stop:
        raise RuntimeError("late or missing exit")
    return rc
