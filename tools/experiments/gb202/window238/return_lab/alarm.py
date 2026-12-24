"""Independent CLOCK_BOOTTIME alarm. Does not issue operations or start workloads."""
import ctypes as C
from dataclasses import asdict
import json
import os
from pathlib import Path
import re
import select
import socket
import struct
import time

from window_budget import WindowPlan

NS = 10**9
GAP = 50_000_000
CLOCK = time.CLOCK_BOOTTIME
LIB = C.CDLL(None, use_errno=True)
LIB.timerfd_create.argtypes = [C.c_int, C.c_int]
LIB.timerfd_settime.argtypes = [C.c_int, C.c_int, C.c_void_p, C.c_void_p]
LIB.timerfd_gettime.argtypes = [C.c_int, C.c_void_p]


def require(value):
    if not value:
        raise ValueError("unverified recovery condition")


def now():
    return time.clock_gettime_ns(CLOCK)


def boot():
    return Path('/proc/sys/kernel/random/boot_id').read_text().strip()


def kernel(fd, when):
    spec = (C.c_long*4)(0, 0, *divmod(when, NS))
    require(LIB.timerfd_settime(fd, 1, C.byref(spec), None) == 0)
    before = now()
    require(LIB.timerfd_gettime(fd, C.byref(spec)) == 0)
    after = now()
    remain = spec[2]*NS + spec[3]
    require(tuple(spec[:2]) == (0, 0) and remain > 0)
    require(before + remain <= when <= after + remain and after < when)


def read_alarm(pid, fd, due):
    before = now()
    info = Path(f"/proc/{pid}/fdinfo/{fd}").read_text()
    after = now()
    require(int(re.search(r'^clockid:\s*(\d+)$', info, re.M)[1]) == CLOCK)
    require(int(re.search(r'^settime flags:\s*([0-9a-f]+)$', info, re.M)[1], 16) == 1)
    left = re.search(r'^it_value:\s*\((\d+),\s*(\d+)\)', info, re.M)
    remain = int(left[1])*NS + int(left[2])
    require(0 < remain and before + remain <= due <= after + remain)
    require(after - before < GAP and after < due)
    return after


def valid(plan, limit):
    require(type(plan) is WindowPlan and type(limit) is int)
    require(plan.lease_end_ns == plan.deadline_ns <= limit <= 2**63 - 1)
    return plan.deadline_ns - plan.reserve_ns


class Alarm:
    def __init__(self, plan, limit, parent=None):
        due = valid(plan, limit)
        fd = LIB.timerfd_create(CLOCK, os.O_CLOEXEC | os.O_NONBLOCK)
        require(fd >= 0)
        self.fd = fd
        try:
            kernel(fd, due)
            read = read_alarm(os.getpid(), fd, due)
            proof = dict(operation=plan.operation, generation=plan.generation,
                         requested_due_ns=due, timer_due_ns=due,
                         confirmed_ns=read, independent=True)
            self.armed = plan.arm(**proof) if parent is None else parent.armed.extend(plan, **proof)
            self.due = due
            self.plan = plan
        except BaseException:
            self.close()
            raise

    def close(self):
        if self.fd >= 0:
            os.close(self.fd)
            self.fd = -1

    def report(self):
        return dict(plan=asdict(self.plan), due=self.due, fd=self.fd,
                    read=read_alarm(os.getpid(), self.fd, self.due),
                    pid=os.getpid(), boot=boot(), unit=os.environ['INVOCATION_ID'])


def send(sock, data):
    raw = json.dumps(data, allow_nan=False).encode()
    require(len(raw) < 4096 and sock.send(raw) == len(raw))


def recv(sock):
    raw = sock.recv(4096)
    if not raw:
        raise EOFError
    require(len(raw) < 4096)
    return json.loads(raw)


def receive(sock, alarm, cutoff, silence_ns):
    stop = min(cutoff, now() + silence_ns)
    while True:
        t = now()
        if t >= stop:
            raise TimeoutError
        ready, _, _ = select.select([sock, alarm.fd], [], [], min((stop-t)/NS, 0.5))
        if alarm.fd in ready or now() >= stop:
            raise TimeoutError
        if sock in ready:
            return recv(sock)


def peer(sock):
    return struct.unpack('3i', sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))


def supervise(sock, owner, operation, limit, verify, recover):
    """The client owns its only connected socket. EOF, timeout or protocol error returns C.
    verify(plan, revision) reads the actual local protections. Never rely on an ACK alone.
    """
    live = pending = None
    cause = 'invalid'
    revision = 0
    try:
        require(peer(sock)[:2] == (owner, os.geteuid()))
        sock.settimeout(1.0)
        initial = recv(sock)
        require(initial['boot'] == boot())
        plan = WindowPlan(**initial['plan'])
        require(plan.operation == operation)
        live = Alarm(plan, limit)
        cutoff = live.due
        send(sock, live.report())
        while True:
            msg = receive(sock, live, cutoff, 500_000_000)
            cmd = msg['cmd']
            if cmd == 'return':
                cause = 'return'
                break
            if cmd == 'pulse':
                require(pending is None and msg['revision'] == revision)
                send(sock, live.report())
                continue
            if cmd == 'prepare':
                require(pending is None and msg['phase'] in ('idle','draining'))
                phase = msg['phase']
                if phase == 'draining':
                    cutoff = min(cutoff, live.plan.start_ns + live.plan.drain_ns)
                require(live.plan.start_ns <= now() < cutoff)
                candidate = WindowPlan(**msg['plan'])
                pending = Alarm(candidate, limit, live)
                send(sock, dict(old=live.report(), new=pending.report()))
                continue
            require(cmd == 'commit' and pending is not None)
            require(msg['revision'] == revision + 1 and msg['phase'] == phase)
            require(type(msg['verified']) is int
                    and pending.armed.confirmed_ns <= msg['verified'] <= now() < cutoff)
            verify(pending.plan, revision+1)
            require(now() - msg['verified'] < GAP and now() < cutoff)
            send(sock, dict(pending=pending.report(), retained=live.report()))
            ack = receive(sock, live, min(cutoff, msg['verified'] + GAP), GAP)
            require(ack == dict(cmd='confirm', revision=revision+1, due=pending.due))
            verify(pending.plan, revision+1)
            read_alarm(os.getpid(), pending.fd, pending.due)
            require(now() < min(cutoff, msg['verified'] + GAP))
            # Allow the peer-loss watchdog to fire before the original cutoff
            # even if the last readback is lost. No further work before readback.
            require(now() + NS < cutoff)
            live.close()
            live, pending = pending, None
            revision += 1
            cutoff = live.due
            send(sock, live.report())
    except EOFError:
        cause = 'loss'
    except TimeoutError:
        cause = 'alarm' if live and now() >= live.due else 'silence'
    finally:
        try:
            recover(cause, revision, live.due if live else 0)
        finally:
            for timer in (pending, live):
                if timer:
                    timer.close()
