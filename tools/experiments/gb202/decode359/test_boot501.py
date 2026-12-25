# SPDX-License-Identifier: MIT
"""Local process-and-pipe tests. No network, external service, Docker or model."""
import io
import json
import os
from pathlib import Path
import select
import signal
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import boot501
import finish501

# Use the exact unchanged observer that gets installed as reader359.py.
import reader504
import types
reader = types.ModuleType("reader359")
exec(compile(reader504.build(), "reader359.py", "exec"), reader.__dict__)
clock = reader._boottime_ns
NS = 1_000_000_000


class MemoryReader:
    ttl_ns = 350_000_000

    def __init__(self, ready):
        self.ready = ready
        self.once = False

    def wait_readable(self, timeout):
        if not self.once:
            self.once = True
            return True
        if self.ready is not None:
            os.write(self.ready, b"W")
            self.ready = None
        time.sleep(timeout)
        return False

    def read(self):
        def packet(index):
            return SimpleNamespace(
                kind="snapshot", source_time_ns=time.monotonic_ns(),
                stats=dict(iteration_index=index, is_dummy=0, ctx_requests=1-index,
                           ctx_tokens=12*(1-index), generation_requests=index,
                           generation_tokens=6*index))
        return SimpleNamespace(error=None, observations=[packet(0), packet(1)])


class FinishTests(unittest.TestCase):
    def simulate(self, slices, ready):
        output = io.StringIO()
        source = SimpleNamespace(wait_readable=lambda timeout: next(ready, False))
        def observe(reader, origin, stop):
            return next(slices)
        code = boot501.capture(source, output, clock, observe, time.monotonic_ns(),
                               clock()+5*NS, finish=lambda: True)
        return code, [json.loads(z) for z in output.getvalue().splitlines()]

    def test_queued_tail_is_written_before_end(self):
        reports = iter([dict(packets=n, outcome="deadline") for n in (33, 2)])
        code, lines = self.simulate(reports, iter([True, False]))
        self.assertEqual(code, 0)
        self.assertEqual([x['packets'] for x in lines[:-1]], [33, 2])
        self.assertEqual(lines[-1], dict(event="end", state="HOLD"))

    def test_integrity_transport_or_stale_never_becomes_end(self):
        for error in ('integrity', 'stale', 'transport', 'no_data', 'unsupported'):
            with self.subTest(error=error):
                reports = iter([dict(packets=8, outcome='deadline'), dict(packets=1, outcome=error)])
                code, lines = self.simulate(reports, iter([True]))
                self.assertEqual(code, 1)
                self.assertEqual([x['outcome'] for x in lines], ['deadline', error])

    def test_backlog_never_becomes_end(self):
        reports = iter([dict(packets=2, outcome='deadline') for _ in range(2)])
        code, lines = self.simulate(reports, iter([True, True]))
        self.assertEqual(code, 1)
        self.assertFalse(any('event' in line for line in lines))

    def test_empty_never_becomes_success(self):
        code, lines = self.simulate(iter([dict(packets=0, outcome='deadline')]), iter([]))
        self.assertEqual((code, lines), (1, []))

    def test_bad_path_or_deadline_is_nonfatal(self):
        for absent in ('invalid', '/does/not/exist/', '/dev/null'):
            self.assertFalse(finish501.finish(parent=os.getpid(), path=absent,
                                              generation=501, deadline_ns=clock()-1))

    def test_fork_and_real_pidfd(self):
        before = signal.getsignal(signal.SIGUSR1)
        with tempfile.TemporaryDirectory(dir=HERE) as name:
            path = Path(name)/'capture'
            r, w = os.pipe()
            pid = os.fork()
            if pid == 0:
                os.close(r)
                try:
                    with path.open('x') as stream:
                        os.fchmod(stream.fileno(),0o600)
                        status = boot501._child(MemoryReader(w),stream,clock,reader._observe,
                                                time.monotonic_ns(),clock()+4*NS,501)
                    os._exit(status)
                except BaseException:
                    os._exit(2)
            os.close(w)
            try:
                self.assertTrue(select.select([r], [], [], 2)[0])
                self.assertEqual(os.read(r, 1), b"W")
                args = dict(parent=os.getpid(), path=path, generation=501, deadline_ns=clock()+2*NS)
                head = json.loads(path.read_text())
                self.assertEqual((head["event"],head["capture_pid"]),('bound',pid))
                wrong = path.with_name("copy")
                wrong.write_bytes(path.read_bytes())
                wrong.chmod(0o600)
                with patch.object(signal,'pidfd_send_signal') as send:
                    for invalid in [dict(generation=502),dict(deadline_ns=clock()-1),dict(path=wrong)]:
                        self.assertFalse(finish501.finish(**{**args, **invalid}))
                    send.assert_not_called()
                with patch.object(signal,'pidfd_send_signal',wraps=signal.pidfd_send_signal) as send:
                    t0=clock()
                    self.assertTrue(finish501.finish(**args))
                    self.assertLess(clock()-t0, 1_500_000_000)
                    send.assert_called_once()
                    self.assertEqual(send.call_args.args[1], signal.SIGUSR1)
                self.assertEqual(signal.getsignal(signal.SIGUSR1), before)
                _, row, end = [json.loads(x) for x in path.read_text().splitlines()]
                self.assertEqual(row['schema'], 'reader504.v1')
                self.assertEqual(row['phases'],{'prefill':1,'decode':1})
                self.assertTrue(row['tail_expired'])
                self.assertEqual(end, dict(event="end", state="HOLD"))
            finally:
                os.close(r)
                _, status = os.waitpid(pid,0)
                self.assertEqual(os.waitstatus_to_exitcode(status),0)


if __name__ == '__main__':
    unittest.main()
