# SPDX-License-Identifier: MIT
"""One Linux test process. All observer calls run under the board sampling lock."""
import socket
import time


class ExitBarrier:
    def __init__(self):
        self.monitor, self.child = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        self.monitor.setblocking(False)
        self.pending = False
        self.requested = False
        self.released = False

    def close(self):
        self.child.close()
        self.monitor.close()

    def before_sample(self):
        """Only a sample started after the worker's completed reset can respond."""
        if self.requested or self.released:
            return
        try:
            if not self.pending:
                if self.monitor.recv(2) != b"D":
                    raise RuntimeError("missing or malformed reset")
                self.pending = True
            if self.monitor.recv(2) != b"":
                raise RuntimeError("duplicate reset")
            self.requested = True
        except BlockingIOError:
            return

    def after_sample(self, trial, check, until_ns, empty):
        """Called only after all card, identity, heat and storage checks succeeded."""
        if not self.requested or self.released or not empty:
            return
        if trial.closed or not trial.absent or trial.observed < 2 or trial.worker is None:
            raise RuntimeError("insufficient worker observations")
        trial.parent.live(trial.parent.pid)
        trial.worker.live(trial.worker.pid)
        check()
        if time.monotonic_ns() >= until_ns:
            raise RuntimeError("late observer release")
        if self.monitor.send(b"E", socket.MSG_NOSIGNAL) != 1:
            raise RuntimeError("failed observer release")
        self.released = True

    def require_release(self):
        if not self.released:
            raise RuntimeError("worker exit not confirmed")
