# SPDX-License-Identifier: MIT
"""Only synthetic service state and simulated time. Never call systemctl."""

from pathlib import Path
import runpy
from types import SimpleNamespace
import unittest


jobs = runpy.run_path(str(Path(__file__).with_name('jobs.py')))
BUSY = '123 worker-private.service start running'
WAIT = '456 other-private.scope stop waiting'
JOB = '''
def managed5():
    trace.append('calendar')
    assert calendar()
    assert not text('systemctl','list-jobs','--no-legend','--plain')
    trace.append('clean')
    return True

def gatecheck(live):
 old_gate19()
 plain()
 assert managed5()
 trace.append('proved')

def eligible55():
 assert not stopped
'''


def fixture(*samples):
    now = [0]
    trace = []
    remaining = iter(samples)

    def text(*args):
        assert args == ('systemctl', 'list-jobs', '--no-legend', '--plain')
        trace.append('jobs')
        value = next(remaining)
        if isinstance(value, Exception):
            raise value
        return value

    def advance(seconds):
        trace.append(('wait', seconds))
        now[0] += int(seconds * 10**9)

    ns = dict(time=SimpleNamespace(sleep=advance), bt=lambda: now[0], trace=trace, o={},
              text=text, stopped=False, have=lambda key: False, calendar=lambda: True,
              old_gate19=lambda: trace.append('gate'), plain=lambda: trace.append('plain'))
    exec(jobs['adapt'](JOB), ns)
    return ns


class Snapshot(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ns = {}
        exec(jobs['SNAPSHOT'] + jobs['VALID'], cls.ns)

    def test_summary(self):
        parse, valid = self.ns['jobs241'], self.ns['valid_jobs241']
        empty = parse('  \n')
        self.assertEqual(empty, {'count': 0, 'class': 'none', 'state': 'none'})
        self.assertFalse(valid(empty))
        for row, name, state, n in (
            (BUSY, 'service', 'running', 1),
            (WAIT, 'scope', 'waiting', 1),
            ('4 backup.timer restart waiting', 'timer', 'waiting', 1),
            ('8 scratch.mount start running', 'other', 'running', 1),
            (BUSY + '\n' + WAIT, 'mixed', 'mixed', 2),
        ):
            summary = parse(row)
            self.assertEqual(summary, {'count': n, 'class': name, 'state': state})
            self.assertTrue(valid(summary))
        for bad in (dict(summary, extra=0), dict(summary, count=True),
                    dict(summary, count=1), dict(summary, count=65536),
                    dict(summary, state='private'), {}, None):
            self.assertFalse(valid(bad))
        compile(jobs['PRECHECK'], '<precheck>', 'exec')

    def test_no_wait_for_invalid_rows(self):
        for value in (None, 'unexpected', '1 a.timer start active', '1 a.timer x running',
                      '7 a.foo stop waiting', '0 b.service start running', BUSY + '\n?', TimeoutError()):
            ns = fixture(value)
            with self.assertRaises((ValueError, TimeoutError)):
                ns['gatecheck'](False, probe_end=25*10**9)
            self.assertNotIn('jobs', ns['o'])
            self.assertFalse(any(isinstance(k, tuple) for k in ns['trace']))


class ReadOnlyProbe(unittest.TestCase):
    def test_clear_and_recheck(self):
        ns = fixture(BUSY, '', '')
        ns['gatecheck'](False, probe_end=25*10**9)
        self.assertEqual(ns['trace'].count(('wait', .25)), 1)
        self.assertEqual(ns['trace'].count('calendar'), 2)
        self.assertEqual(ns['trace'].count('jobs'), 3)
        self.assertEqual(ns['trace'][-2:], ['clean', 'proved'])
        self.assertEqual(ns['o']['jobs'], {'count': 1, 'class': 'service', 'state': 'running'})
        ns = fixture('')
        ns['gatecheck'](False, probe_end=25*10**9)
        self.assertEqual(ns['trace'], ['gate', 'plain', 'calendar', 'jobs', 'clean', 'proved'])
        self.assertEqual(ns['o'], {})

    def test_no_wait_after_entry_or_at_launch_or_recovery(self):
        for kwargs in ({'live': False}, {'live': True, 'probe_end': 25*10**9},
                       {'live': False, 'probe_end': 8*10**9}, None):
            ns = fixture(BUSY)
            with self.assertRaises(ns['JobBusy241']):
                if kwargs is None:
                    ns['managed5']()
                else:
                    ns['gatecheck'](**kwargs)
            self.assertEqual(ns['trace'].count('jobs'), 1)
            self.assertNotIn(('wait', .25), ns['trace'])
        for record in ('budget', 'intent', 'entry', 'start', 'halt', 'cut'):
            ns = fixture(BUSY)
            ns['have'] = lambda k: k == record
            with self.assertRaises(AssertionError):
                ns['gatecheck'](False, probe_end=25*10**9)
            self.assertNotIn(('wait', .25), ns['trace'])

    def test_persistent_and_reappearing_jobs(self):
        for queue in ((BUSY, WAIT), (BUSY, '', WAIT)):
            ns = fixture(*queue)
            with self.assertRaises(ns['JobBusy241']):
                ns['gatecheck'](False, probe_end=25*10**9)
            self.assertEqual(ns['trace'].count(('wait', .25)), 1)
            self.assertEqual(ns['o']['jobs']['class'], 'scope')
            self.assertNotIn('proved', ns['trace'])

    def test_calendar_change_cancellation_and_timeout(self):
        ns = fixture(BUSY, '')
        ns['calendar'] = iter([True, False]).__next__
        with self.assertRaises(AssertionError):
            ns['gatecheck'](False, probe_end=25*10**9)
        self.assertNotIn('proved', ns['trace'])
        for key, value, exc in [('stopped', True, AssertionError), ('bt', lambda: 24*10**9, TimeoutError)]:
            ns = fixture(BUSY)
            ns['time'].sleep = lambda seconds: ns.update({key: value})
            with self.assertRaises(exc):
                ns['gatecheck'](False, probe_end=25*10**9)

    def test_only_opt_in_from_dry_or_ready(self):
        src = {"release/dry.inc": "_phase='before-probes'\ng['gatecheck'](False)\nprint(json.dumps(result))",
               "release/ready.inc": "def sample():\n g['gatecheck'](False)\nprint(json.dumps(r))",
               "release/launch.inc": "launch", "controller.py": ""}
        out = jobs['probes'](src)
        self.assertIn("g['gatecheck'](False,probe_end=_probe_end)", out["release/dry.inc"])
        self.assertEqual(out['release/ready.inc'].count('_wait_jobs=False'), 1)
        self.assertIn("if _wait_jobs else 0", out['release/ready.inc'])
        self.assertEqual(out['release/launch.inc'], src['release/launch.inc'])
        self.assertIn("def valid_jobs241", out['controller.py'])
        with self.assertRaises(ValueError):
            jobs['probes'](out)
        with self.assertRaises(ValueError):
            jobs['adapt'](JOB.replace('assert managed5()', 'assert True'))


if __name__ == '__main__':
    unittest.main()
