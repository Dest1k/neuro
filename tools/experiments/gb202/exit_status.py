"""Offline GB202 experiment for a single already bound Linux child.

Only the controller reaps its child. A local status, record or notification
cannot confirm the independent observer, cleanup of descendants or GPU return.
"""

import os
import select
import signal
import subprocess
import time

STATUS_NS = 7_300_000_000
COMMAND_NS = 7_500_000_000
CLEANUP_NS = 100_000_000
MS = 1_000_000


def _command_deadline(start_ns, command_end_ns=None):
    """Both budgets start before launch. The caller can only shorten them."""
    if type(start_ns) is not int or start_ns < 0:
        raise ValueError("invalid start")
    limit = start_ns + COMMAND_NS
    if command_end_ns is None:
        return limit
    if type(command_end_ns) is not int:
        raise ValueError("invalid command deadline")
    return min(limit, command_end_ns)


def _notice_pending(gate):
    """Check only the precondition for consuming status, never ACK delivery."""
    # The earlier status-only experiment has neither phase nor send lock.
    # A mixed/partial upgrade must not fall back to its old boolean.
    if hasattr(gate, "finished"):
        return (
            not hasattr(gate, "ack_phase")
            and not hasattr(gate, "ack_once")
            and gate.finished is False
        )
    once = getattr(gate, "ack_once", None)
    # The writer claims the attempt before it changes the phase to writing.
    return (
        getattr(gate, "ack_phase", None) == "open"
        and once is not None
        and once.locked() is False
    )


def wait_bound(
    process, identity, gate, start_ns, *, command_end_ns=None, stop_on_timeout=False
):
    """Return a real exit code or negative signal. Missing status is an error.

    Never use a competing Popen.poll(), wait(), communicate() or a SIGCHLD
    reaper. Do not retry with a PID lookup or fall back to Popen.wait().
    Only opt into timeout cleanup for the controller's own disposable child.
    A late status updates the owned Popen but cannot convert timeout to success.
    """
    if type(stop_on_timeout) is not bool:
        raise ValueError("invalid cleanup option")
    outer = _command_deadline(start_ns, command_end_ns)
    stop = min(start_ns + STATUS_NS, outer)
    fd = identity.pfd
    attempted = False

    def pinned():
        if not (
            gate.bound is True
            and gate.released is True
            and _notice_pending(gate)
            and gate.proc is process
            and identity.pid == process.pid
            and identity.pfd == fd
        ):
            raise RuntimeError("unbound exit")
        current = os.fstat(fd)
        if (current.st_dev, current.st_ino) != gate.pin.pidfd or not os.path.samestat(
            current, os.fstat(gate.fd)
        ):
            raise RuntimeError("pidfd changed")

    def timeout():
        return subprocess.TimeoutExpired(process.args, max(0, stop - start_ns) / 1e9)

    def consume(*, diagnostic=False):
        nonlocal attempted
        pinned()
        if attempted or process.returncode is not None or not identity.exited():
            raise RuntimeError("pidfd not ready")
        if not diagnostic and time.monotonic_ns() >= stop:
            raise timeout()
        attempted = True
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
        # The kernel already consumed this status, even on a late return.
        process.returncode = rc
        pinned()
        if not identity.exited():
            raise RuntimeError("lost pidfd exit")
        if not diagnostic and time.monotonic_ns() >= stop:
            raise timeout()
        return rc

    def cleanup():
        until = min(outer, time.monotonic_ns() + CLEANUP_NS)
        pinned()
        if process.returncode is not None:
            raise RuntimeError("already consumed")
        if not identity.exited():
            pinned()
            try:
                signal.pidfd_send_signal(fd, signal.SIGKILL)
            except ProcessLookupError:
                pass  # The child may have exited between the check and signal.
            poller.poll(max(0, (until - time.monotonic_ns()) // MS))
        consume(diagnostic=True)

    pinned()
    if process.returncode is not None:
        raise RuntimeError("unbound exit")
    poller = select.poll()
    poller.register(fd, select.POLLIN)
    try:
        remaining = stop - time.monotonic_ns()
        if remaining <= 0 or not poller.poll((remaining + MS - 1) // MS):
            raise timeout()
        if time.monotonic_ns() >= stop:
            raise timeout()
        return consume()
    except subprocess.TimeoutExpired as failure:
        if stop_on_timeout and not attempted:
            try:
                cleanup()
            except Exception as secondary:  # noqa: BLE001 - cleanup must preserve the timeout.
                failure.add_note("cleanup unconfirmed: " + type(secondary).__name__)
        raise


def record_reap(rc, write_end, reaped, *, start_ns, command_end_ns=None):
    """Bound completion of the local record and reap notification.

    Call after preparing the record, including hashing, with the original
    launch timestamp. Reaping also needs reporting on a nonzero exit.
    A callback can have visible effects before a deadline failure is known.
    """
    if type(rc) is not int or not -64 <= rc <= 255:
        raise ValueError("invalid exit code")
    deadline_ns = _command_deadline(start_ns, command_end_ns)
    if time.monotonic_ns() >= deadline_ns:
        raise RuntimeError("late before end")
    write_end()
    if time.monotonic_ns() >= deadline_ns:
        raise RuntimeError("late end write")
    reaped(rc)
    if time.monotonic_ns() >= deadline_ns:
        raise RuntimeError("late reap notification")


def require_observer_delivery(ack_read, recorded, expected_peer):
    """Join two already verified inputs for the same worker exit.

    The saved receipt carries PID, UID and GID. The independent launch
    observation additionally carries process birth, checked separately
    against both launch records. Never infer receipt from a local write,
    a successful exit, or a legacy record with no delivery information.
    """
    if ack_read is not True:
        raise ValueError("observer read unconfirmed")
    if (
        type(recorded) is not list
        or len(recorded) != 3
        or type(expected_peer) not in (tuple, list)
        or len(expected_peer) != 4
        or any(type(value) is not int for value in (*recorded, *expected_peer))
    ):
        raise ValueError("invalid observer identity")
    pid, birth, uid, gid = expected_peer
    if not (
        0 < pid < 2**31
        and birth > 0
        and 0 <= uid < 2**32 - 1
        and 0 <= gid < 2**32 - 1
        and recorded == [pid, uid, gid]
    ):
        raise ValueError("inconsistent observer identity")


def finalize_receipt(store, root, witness, pin, token, observer_status):
    """Expose the seal only together with the verified live readback.

    Commit consumes the reservation even on a failed observer exit. A file
    can survive a failed commit or read. Never rebuild a seal from it or
    retry the reservation. Historical reads have their own time checks.
    """
    seal = store.commit(root, witness, pin, token, observer_status)
    if type(observer_status) is not int or observer_status != 0:
        raise ValueError("observer failed")
    row, read = store.read_receipt(root, witness, pin, seal)
    if row["credit"] is not False or type(read) is not bool:
        raise ValueError("invalid observer receipt")
    if time.monotonic_ns() >= pin.deadline_ns:
        raise TimeoutError("late observer readback")
    return seal, row, read


def child_snapshot_reader(read_text, deadline_ns, error, now):
    """Use one retry across all cleanup passes, including the final check.

    A nonempty snapshot is only a list for best-effort cleanup. The caller
    still verifies each child's identity and parentage. An empty list can
    confirm timely cleanup only if the read itself finished before expiry.
    """
    retry = True

    def snapshot():
        nonlocal retry
        for _ in range(2):
            try:
                children = [int(pid) for pid in read_text().split()]
            except BaseException as extra:
                error.add_note("children read: " + type(extra).__name__)
                if (
                    not retry
                    or not isinstance(extra, (OSError, ValueError, KeyboardInterrupt))
                    or now() >= deadline_ns
                ):
                    error.add_note("children not confirmed clear")
                    raise
                retry = False
                continue
            if not children and now() >= deadline_ns:
                error.add_note("children not confirmed clear")
                raise TimeoutError("late empty child list")
            return children

    return snapshot
