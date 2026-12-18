"""Finite pidfd lifetime for one measured child. Linux, local use only."""
import os
from pathlib import Path
import select


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


class Identity:
    def __init__(self, pid, ppid, uid, exe, cgroup):
        self.pid = pid
        self.ppid, self.uid, self.cgroup = ppid, uid, cgroup
        self.pfd = os.pidfd_open(pid)
        self.image = None
        try:
            require(not self.exited(), "dead before pin")
            path = Path("/proc") / str(pid)
            fields = (path/"stat").read_text().rsplit(")", 1)[1].split()
            self.birth = int(fields[19])
            self.image = os.open(path/"exe", os.O_PATH | os.O_CLOEXEC)
            self.binary = Path(exe).stat()
            require(int(fields[1]) == ppid and path.stat().st_uid == uid and
                    (path/"cgroup").read_bytes() == cgroup and
                    os.path.samestat(self.binary, os.fstat(self.image)), "foreign worker")
            snap = (path/"stat").read_text().rsplit(")", 1)[1].split()
            require(int(snap[1]) == ppid and int(snap[19]) == self.birth and
                    os.path.samestat(self.binary, (path/"exe").stat()) and
                    not self.exited(), "identity changed")
        except BaseException:
            self.close()
            raise

    def exited(self):
        poller = select.poll()
        poller.register(self.pfd, select.POLLIN)
        result = poller.poll(0)
        if not result:
            return False
        require(result in ([(self.pfd, select.POLLIN)],
                           [(self.pfd, select.POLLIN | select.POLLHUP)]), "pidfd failure")
        return True

    def live(self, pid):
        require(pid == self.pid and not self.exited() and
                os.path.samestat(self.binary, os.fstat(self.image)), "lost live worker")

        path = Path("/proc") / str(pid)
        info = (path/"stat").read_text().rsplit(")", 1)[1].split()
        require(int(info[19]) == self.birth and int(info[1]) == self.ppid and
                path.stat().st_uid == self.uid and (path/"cgroup").read_bytes() == self.cgroup and
                os.path.samestat(self.binary, (path/"exe").stat()) and not self.exited(),
                "changed live identity")

    def close(self):
        if self.image is not None:
            os.close(self.image)
        os.close(self.pfd)


class Trial:
    """One parent and one CUDA worker. Never reuse a previous job's PID."""
    def __init__(self, parent, uid, miner, interpreter, cgroup):
        self.uid, self.miner, self.cgroup = uid, miner, cgroup
        self.parent = Identity(parent, os.getpid(), uid, interpreter, cgroup)
        self.worker = None
        self.observed = 0
        self.absent = False
        self.closed = False

    def observe(self, ordinal, pid):
        require(not self.closed and ordinal == 0, "unexpected device")
        if pid is None:
            if self.worker is not None:
                self.absent = True
            return
        require(not self.absent, "context reappeared")
        self.parent.live(self.parent.pid)
        if self.worker is None:
            self.worker = Identity(pid, self.parent.pid, self.uid, self.miner, self.cgroup)
        # A late NVML row with a terminated pidfd is rejected. Never accept ENOENT.
        self.worker.live(pid)
        self.observed += 1

    def finish(self, rc, empty_contexts, empty_group, valid):
        require(not self.closed and rc == 0 and valid and self.observed > 1 and
                self.absent and empty_contexts and empty_group and self.worker.exited()
                and self.parent.exited(), "unconfirmed exit")
        self.closed = True
        self.worker.close()
        self.parent.close()
