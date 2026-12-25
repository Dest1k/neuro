# SPDX-License-Identifier: MIT
"""Request end only from the known capture child after EOF and verified drain.

Caller holds the operation lock and checks pin, activation and remaining time.
Return value attests only closed file framing, never measurement quality.
One attempt per capture. Never reuse an ambiguous outcome.
"""
import json
import os
from pathlib import Path
import select
import signal
import stat
import time


def _match(child, parent, header, identity):
    proc = Path("/proc", str(child))
    fields = dict(line.split(":", 1) for line in (proc/"status").read_text().splitlines())
    ticks = int((proc/"stat").read_bytes().rsplit(b") ", 1)[1].split()[19])
    return (child != parent and int(fields["PPid"]) == parent
            and int(fields["NSpid"].split()[-1]) == header["capture_pid"]
            and ticks == header["capture_start_ticks"]
            and int(fields["SigCgt"], 16) & (1 << (signal.SIGUSR1 - 1))
            and os.path.samestat((proc/"fd"/str(header["capture_fd"])).stat(), identity))


def _finish(parent, path, generation, deadline_ns):
    if (type(parent) is not int or parent <= 1 or type(generation) is not int
            or generation <= 0 or type(deadline_ns) is not int):
        return False
    path = Path(path)
    if not path.is_absolute() or ".." in path.parts:
        return False
    proc = Path("/proc", str(parent))
    target = proc/"root"/path.relative_to("/")
    flags = os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW
    with os.fdopen(os.open(target, flags), "rb") as stream:
        identity = os.fstat(stream.fileno())
        if (not stat.S_ISREG(identity.st_mode) or identity.st_nlink != 1
                or stat.S_IMODE(identity.st_mode) != 0o600):
            return False
        header = json.loads(stream.readline(2048))
        if (header["event"] != "bound" or header["state"] != "HOLD"
                or header["generation"] != generation
                or not all(type(header[k]) is int and header[k] > 0
                           for k in ("generation", "capture_pid", "capture_start_ticks", "capture_fd"))):
            return False
        children = (proc/"task"/str(parent)/"children").read_text().split()
        for child in map(int, children):
            try:
                fd = os.pidfd_open(child)
            except ProcessLookupError:
                continue
            try:
                try:
                    matches = _match(child, parent, header, identity)
                except (FileNotFoundError, ProcessLookupError):
                    continue
                if not matches:
                    continue
                clock = lambda: time.clock_gettime_ns(time.CLOCK_BOOTTIME)
                until = min(deadline_ns, clock() + 1_500_000_000)
                if clock() >= until or not os.path.samestat(target.lstat(), identity):
                    return False
                signal.pidfd_send_signal(fd, signal.SIGUSR1)
                timeout = max(0, until - clock()) / 1e9
                if not select.select([fd], [], [], timeout)[0]:
                    return False
                tail = b'{"event":"end","state":"HOLD"}\n'
                stream.seek(-len(tail), os.SEEK_END)
                return (stream.read() == tail and os.path.samestat(target.lstat(), identity)
                        and clock() <= until)
            finally:
                os.close(fd)
    return False


def finish(*, parent, path, generation, deadline_ns):
    """An unavailable or incomplete capture must not obstruct service return."""
    try:
        return _finish(parent, path, generation, deadline_ns)
    except Exception:
        return False
