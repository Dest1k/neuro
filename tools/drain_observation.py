"""Measure the first read of each requested HOLD on Linux, without piping stdout."""

import ctypes
import hashlib
import os
import select
import time
from contextlib import ExitStack, contextmanager


@contextmanager
def observe(paths):
    """One read-only tail per regular output. Only active during an existing wait."""
    libc = ctypes.CDLL(None, use_errno=True)
    with ExitStack() as stack:
        tails = {}
        for key, path in paths.items():
            stream = stack.enter_context(path.open("rb", buffering=0))
            fd = libc.inotify_init1(os.O_CLOEXEC | os.O_NONBLOCK)
            if fd < 0:
                raise OSError(ctypes.get_errno(), "inotify_init1")
            stack.callback(os.close, fd)
            if libc.inotify_add_watch(fd, os.fsencode(path), 0x02) < 0:  # IN_MODIFY
                raise OSError(ctypes.get_errno(), "inotify_add_watch")
            tails[fd] = (key, stream)
        yield _Observer(tails)


class _Observer:
    def __init__(self, tails):
        self.tails = tails
        self.pending = {}
        self.ready = set()

    def arm(self):
        # Before request entry, so even an ACK written during the broadcast is visible.
        self.pending = {}
        self.ready.clear()
        for fd, (_, stream) in self.tails.items():
            stream.seek(0, os.SEEK_END)
            self.pending[fd] = bytearray()

    def wait(self, seconds, sequences, reads, *, return_when_ready=False):
        """Keep the original heartbeat cadence unless a waiting client needs the ACKs."""
        deadline = time.perf_counter_ns() + int(seconds * 1e9)
        while (remaining := deadline - time.perf_counter_ns()) > 0:
            if not self.pending:
                if not return_when_ready:
                    time.sleep(remaining / 1e9)
                return
            ready, _, _ = select.select(
                self.pending, [], [], 0 if self.ready else remaining / 1e9
            )
            for fd in ready:
                # A notification can cover several writes, or belong to an earlier
                # phase. Only the return of a read containing the LF is evidence.
                os.read(fd, 65536)
                self.ready.add(fd)
            # Keep unread notifications across heartbeat boundaries. Take
            # one chunk per ready device per pass so no writer monopolizes it.
            for fd in list(self.ready):
                if time.perf_counter_ns() >= deadline:
                    return
                key, stream = self.tails[fd]
                buf = self.pending[fd]
                prefix = f"NDRAIN2 {sequences[key]} ".encode("ascii")
                chunk = stream.read(65536)
                received = time.perf_counter_ns()
                if len(chunk) < 65536:
                    self.ready.discard(fd)
                if stream.tell() > 16 * 1024**2:
                    raise ValueError("oversized worker output")
                start = 0
                search = len(buf)
                buf.extend(chunk)
                while (end := buf.find(b"\n", search)) != -1:
                    end += 1
                    if buf.startswith(prefix, start):
                        line = buf[start:end]
                        reads[key] = {
                            "read_ns": received,
                            "end_offset": stream.tell() - len(buf) + end,
                            "line_sha256": hashlib.sha256(line).hexdigest(),
                        }
                        del self.pending[fd]
                        self.ready.discard(fd)
                        break
                    search = start = end
                del buf[:start]


def checked_read(output, record, sequence, earliest_ns, last_ns):
    """Bind the observer to the exact line already validated by _record_bytes."""
    if not isinstance(record, dict) or not record:
        raise ValueError("missing drain read")
    end, stamp = record.get("end_offset"), record.get("read_ns")
    if not (type(end) is int and 0 < end <= len(output) and output[end - 1] == 10):
        raise ValueError("incomplete drain read")
    start = output.rfind(b"\n", 0, end - 1) + 1
    line = output[start:end]
    if not (
        line.startswith(f"NDRAIN2 {sequence} ".encode("ascii"))
        and b"\r" not in line
        and hashlib.sha256(line).hexdigest() == record.get("line_sha256")
    ):
        raise ValueError("wrong drain read")
    if not (type(stamp) is int and earliest_ns <= stamp <= last_ns):
        raise ValueError("wrong drain read time")
    return stamp
