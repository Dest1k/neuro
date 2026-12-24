# SPDX-License-Identifier: MIT
"""In-memory upgrade timer fixtures. No live services, kernel timers or proc reads."""
from hashlib import sha256
import json
from pathlib import Path
import re
import shlex
import struct
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, call, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
from tools.experiments.gb202.upgrade241 import clock241


# A synthetic caller with the same insertion points and no operator data.
SAMPLE = """
def owned_timer6(name):
 return True
def launch53(timer):
 args=['--property=RuntimeMaxSec=115s','--property=TimeoutStopSec=3s']
 if timer:args+=['obsolete']
 return args
def alarm_due58():
 return -1
def arm58():
 early58('armed')
 rec('armed',due=due)
def watchdog():
 assert False
 assert have('verifier-ready')
 assert readrec('armed')['due']==alarm_due58()
def rescue58():
 pass
def perform(action):
 if action=='postapply':
  if not have('released'):
   fcntl.flock(10,fcntl.LOCK_EX|fcntl.LOCK_NB)
   if not have('released'):restore()
  return
 if action=='answer':return
 assert False
"""
NS = 10**9
ID = 'c' * 32
INFO = """clockid: 7
ticks: 0
settime flags: 01
it_value: (44, 500000000)
it_interval: (0, 0)
"""
STATE = f"""ActiveState=active
SubState=running
MainPID=20
InvocationID={ID}
ExecStopPost=test watchpost"""
OK = dict(SERVICE_RESULT="success", EXIT_CODE="exited", EXIT_STATUS="0")


class Clock(unittest.TestCase):
    def setUp(self):
        self.events = {}
        self.now = 10 * NS + NS // 2
        self.due = 55 * NS
        self.fd = Mock()
        self.fd.read_text.return_value = INFO
        self.os = SimpleNamespace(environ=dict(INVOCATION_ID=ID), getpid=lambda: 20,
                                  O_CLOEXEC=1, O_NONBLOCK=2, read=Mock(), close=Mock(),
                                  fsencode=lambda value: b"mock")
        self.lib = Mock()
        self.lib.inotify_init1.return_value = 9
        self.lib.inotify_add_watch.return_value = 2
        self.lib.timerfd_create.return_value = 8
        self.lib.timerfd_settime.return_value = 0
        self.poll = Mock()
        self.ns = dict(
            os=self.os, select=SimpleNamespace(POLLIN=1, poll=lambda: self.poll),
            ctypes=SimpleNamespace(CDLL=lambda *a, **k: self.lib, c_int=int, c_void_p=int,
                                   c_long=SimpleLong(), byref=tuple, get_errno=lambda: 5),
            struct=struct, time=SimpleNamespace(CLOCK_BOOTTIME=7), re=re, json=json,
            epoch58=lambda: 10*NS, ALARM58=45, STOP58=3, RESCUE58=115, APPLY58=40,
            EARLY58={'armed': 3}, watch="demo", base="fixture",
            ctl=Mock(return_value=STATE), P=Mock(return_value=self.fd),
            readrec=self.events.__getitem__, have=self.events.__contains__,
            rec=self.record, integrity=Mock(), bt=lambda: self.now,
            ticket=lambda: ["interpreter", "-c", "assert 'x' == \"x\""],
            fcntl=SimpleNamespace(flock=Mock(), LOCK_EX=2, LOCK_NB=4),
            restore=Mock(side_effect=lambda: self.record("released")))
        with patch.object(clock241, "SOURCE_SHA256", sha256(SAMPLE.encode()).hexdigest()):
            code = clock241.adapt(SAMPLE)
        exec(compile(code, "<synthetic>", "exec", optimize=0), self.ns)

    def record(self, name, **fields):
        self.assertNotIn(name, self.events)
        self.events[name] = dict(t=[0, self.now], **fields)

    def ready(self):
        self.record("watch-ready", pid=20, fd=8, due=self.due, unit=ID)

    def test_pin_and_watch_properties(self):
        with self.assertRaises(ValueError):
            clock241.adapt(SAMPLE)
        args = self.ns["launch53"](True)
        self.assertNotIn("obsolete", args)
        self.assertIn("--property=RuntimeMaxSec=48s", args)
        self.assertIn("--property=TimeoutStopSec=115s", args)
        self.assertIn("--property=KillSignal=SIGKILL", args)
        self.assertEqual(shlex.split(args[-1].split("=", 2)[2]), self.ns["ticket"]()+["watchpost"])
        self.assertIn("--property=TimeoutStopSec=3s", self.ns["launch53"](False))
        with self.assertRaises(AssertionError):
            self.ns["owned_timer6"]("demo.timer")

    def test_arm_and_process_binding(self):
        self.ready()
        self.ns.update(wait_record58=Mock(), early58=Mock())
        self.ns["arm58"]()
        self.ns["wait_record58"].assert_called_once_with("watch-ready", 3)
        self.assertEqual(self.events["armed"]["due"], self.due)
        self.record("verifier-ready")
        self.ns["watchdog"]()
        for bad in (STATE.replace(ID, "e"*32), STATE.replace("20", "21"),
                    STATE.replace("running", "dead"), STATE.replace("watchpost", "missing")):
            self.ns["ctl"].side_effect = [STATE, bad]
            with self.assertRaises(AssertionError):
                self.ns["watchdog"]()
        self.ns["ctl"].side_effect = None
        self.events["watch-ready"]["due"] += 1
        with self.assertRaises(AssertionError):
            self.ns["watchdog"]()

    def test_kernel_readback(self):
        for old, new in (("clockid: 7", "clockid: 1"), ("flags: 01", "flags: 00"),
                         ("ticks: 0", "ticks: 1"), ("44, 500", "44, 501"),
                         ("(0, 0)", "(1, 0)"), ("clockid: 7", "clockid: 7\nclockid: 7")):
            self.fd.read_text.return_value = INFO.replace(old, new)
            with self.subTest(field=old), self.assertRaises((ValueError, AssertionError)):
                self.ns["read241"](20, 8, self.due)
        self.fd.read_text.return_value = INFO
        self.ns["bt"] = Mock(side_effect=[self.now, self.now + 50_000_000])
        with self.assertRaises(AssertionError):
            self.ns["read241"](20, 8, self.due)

    def test_early_release_before_poll(self):
        self.record("released")
        self.ns["rescue58"]()
        self.lib.timerfd_create.assert_called_once_with(7, 1)
        self.lib.timerfd_settime.assert_called_once_with(8, 1, (0, 0, 55, 0), None)
        self.poll.poll.assert_not_called()
        self.assertEqual(self.os.close.call_args_list, [call(9), call(8)])
        self.os.environ.update(OK)
        self.ns["perform"]("watchpost")
        self.assertEqual(list(self.events), ["released", "watch-ready", "rescue-start", "rescue-end"])
        self.ns["restore"].assert_not_called()

    def test_early_release_after_subscribe(self):
        self.poll.poll.side_effect = [[(9, 1)]]
        def wake(fd, size):
            self.record("released")
            return b"fixture"
        self.os.read.side_effect = wake
        self.ns["rescue58"]()
        self.os.read.assert_called_once_with(9, 65536)
        self.lib.timerfd_settime.assert_called_once()

    def test_expiry_runs_recovery(self):
        self.poll.poll.side_effect = [[(8, 1)]]
        def expire(fd, size):
            self.now = self.due
            return struct.pack("=Q", 1)
        self.os.read.side_effect = expire
        self.ns["rescue58"]()
        self.os.environ.update(OK)
        self.ns["perform"]("watchpost")
        self.ns["restore"].assert_called_once_with()
        self.assertEqual(list(self.events), ["watch-ready", "rescue-start", "released", "rescue-end"])

    def test_lost_watch_joins_primary(self):
        self.os.environ["SERVICE_RESULT"] = "timeout"
        # The primary releases while the failed watch waits for the same lock.
        lock = self.ns["fcntl"].flock
        lock.side_effect = lambda *a: self.record("released")
        self.ns["perform"]("watchpost")
        lock.assert_called_once_with(10, 2)
        self.assertEqual(list(self.events), ["rescue-start", "released", "rescue-end"])
        self.ns["restore"].assert_not_called()

    def test_early_service_failure(self):
        self.lib.timerfd_settime.return_value = -1
        with self.assertRaises(OSError):
            self.ns["rescue58"]()
        self.assertNotIn("watch-ready", self.events)
        self.os.close.assert_called_once_with(8)
        self.ns["perform"]("watchpost")
        self.ns["restore"].assert_called_once_with()

    def test_no_false_success(self):
        self.ns["restore"].side_effect = RuntimeError("unconfirmed")
        with self.assertRaises(RuntimeError):
            self.ns["perform"]("watchpost")
        self.assertEqual(list(self.events), ["rescue-start"])


class SimpleLong:
    def __mul__(self, count):
        return lambda *values: values


if __name__ == "__main__":
    unittest.main()
