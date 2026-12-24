# SPDX-License-Identifier: MIT
"""In-memory fault injection. No kernel locks, live services or operational inputs."""

import contextlib
from pathlib import Path
import runpy
from types import SimpleNamespace
import unittest


def sibling(file):
    return runpy.run_path(str(Path(__file__).with_name(file)))


adapt = sibling("revoke.py")["adapt"]
watchpost = "def watchpost241():" + sibling("clock241.py")["_CLOCK"].split("def watchpost241():")[1]
SAMPLE = watchpost + """
def rec(k,**kw):
 t,p=stage(k,kw),k
 try: os.link(t,p)
 finally:t.unlink()

def drain():
    ncheck(finish_rules())
def route():
    ncheck(handover5())
def transaction():
 launch53(verifier,'verify',VERIFY58)
 pause()
 ncheck(guard())
 pause()
 launch53(side,'answer',135)
 pause()
 bind55(line)
 pause()
 rec('entry')
 ncheck('mapping')
 rec('cut',ttl_ms=ttl)
 pause()
 drain()
 pause()
 rec('halt',drained=drained)
 ctl('stop',unit,timeout=6)
 pause()
 move53(ORIG,NEW)
 pause()
 ctl('start',unit,timeout=6)
 pause()
 route()
 pause()
 rec('committed',started=True,at=0)
 open53()

def restore53():
 reconcile(address)
 open53()

def perform(action):
 if action=='postapply':
  if have('budget') and not have('released'):
   integrity()
   global address
   address=ORIGINAL_VIP
   with (base/'mutex').open('a') as f:
    fcntl.flock(f.fileno(),fcntl.LOCK_EX)
    if not have('released'):restore53()
  return
 if action=='watchpost':return watchpost241()
 assert action=='apply'
 try:
  with (base/'mutex').open('a') as f,ac.lock():
   fcntl.flock(f.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
   rec('start')
   try:transaction()
   except BaseException:
    try:rec('failure')
    finally:
     if have('budget'):restore53()
 finally:rec('ended')
"""

EFFECTS = ['verify', 'guard', 'answer', 'marker', 'mapping', 'finish',
           'stop', 'exchange', 'start', 'handover']


class Fixture:
    """Two independent interpreter namespaces, one record store and mutex."""
    def __init__(self):
        self.events = {'budget': {}, 'watch-ready': dict(pid=4, fd=7, due=45), 'armed': dict(due=45)}
        self.effects = []
        self.timer = True
        self.lock = None
        self.fault = lambda: None
        self.staged = lambda name: None
        self.after = lambda name: None
        self.release_count = 0
        self.reconciled = []
        self.primary = self.job()
        self.primary.update(ac=SimpleNamespace(lock=contextlib.nullcontext), address='original')
        self.watch = self.job()

    def __truediv__(self, path):
        assert path == 'mutex'
        return self

    @contextlib.contextmanager
    def open(self, mode):
        assert mode == 'a' and self.lock is None
        try:
            yield SimpleNamespace(fileno=lambda: 8)
        finally:
            self.lock = None

    def flock(self, fd, flags):
        assert fd == 8 and flags in (2, 6)
        self.lock = flags

    def timerfd(self, pid, fd, due):
        assert (pid, fd, due) == (4, 7, 45)
        if not self.timer:
            raise OSError("watch lost")

    def stage(self, key, fields):
        self.staged(key)
        return SimpleNamespace(fields=fields, unlink=lambda: None)

    def publish(self, src, dst):
        if dst in ('rescue-start', 'committed', 'entry', 'cut', 'halt'):
            assert self.lock is not None
        assert dst not in self.events
        self.events[dst] = src.fields

    def effect(self, name):
        assert self.lock == 6 and 'released' not in self.events
        self.effects.append(name)
        self.after(name)

    def pause(self):
        assert self.lock is None
        self.fault()

    def reopen(self):
        assert self.lock in (2, 6) and 'released' not in self.events
        self.release_count += 1
        self.events.update(opened={}, released={})

    def reconcile(self, address):
        assert self.lock == 2 and address == 'original'
        self.reconciled.append('committed' in self.events)

    def early(self, stage):
        assert self.lock == 6 and 'rescue-start' not in self.events

    def job(self):
        ns = dict(contextlib=contextlib, base=self, os=SimpleNamespace(link=self.publish, environ={}),
                  fcntl=SimpleNamespace(LOCK_EX=2, LOCK_NB=4, flock=self.flock),
                  have=self.events.__contains__, readrec=self.events.__getitem__, stage=self.stage,
                  read241=self.timerfd, due241=lambda: 45, early58=self.early, pause=self.pause,
                  guard=lambda: 'guard', finish_rules=lambda: 'finish', handover5=lambda: 'handover',
                  ncheck=self.effect, launch53=lambda _, name, seconds: self.effect(name),
                  bind55=lambda _: self.effect('marker'), ctl=lambda verb, *a, **k: self.effect(verb),
                  move53=lambda *a: self.effect('exchange'), reconcile=self.reconcile,
                  ORIGINAL_VIP='original', open53=self.reopen, integrity=lambda: None,
                  line='', ttl=0, unit='', ORIG='', NEW='', side='', drained=[], verifier='', VERIFY58=0)
        exec(compile(adapt(SAMPLE), '<fixture>', 'exec', optimize=0), ns)
        return ns

    def lost(self):
        self.timer = False
        self.watch['perform']('watchpost')


class Revoke(unittest.TestCase):
    def test_watch_during_every_read_only_pause(self):
        for size in range(1, len(EFFECTS) + 1):
            with self.subTest(size=size):
                f = Fixture()
                f.fault = lambda: f.lost() if len(f.effects) == size else None
                f.primary['perform']('apply')
                self.assertEqual(f.effects, EFFECTS[:size])
                self.assertEqual(f.reconciled, [False])
                self.assertEqual(f.release_count, 1)
                self.assertIn('rescue-end', f.events)
                self.assertIn('failure', f.events)
                self.assertNotIn('committed', f.events)

    def test_before_entry_and_no_apply_globals(self):
        f = Fixture()
        f.lost()
        f.primary['perform']('apply')
        self.assertEqual(f.effects, [])
        self.assertEqual(f.release_count, 1)
        self.assertNotIn('ac', f.watch)

    def test_lost_timer_before_hook_and_during_commit_fsync(self):
        for point in ['initial', 'guard', 'answer', 'marker', 'exchange', 'committed']:
            with self.subTest(point=point):
                f = Fixture()
                def drop(name):
                    if name == point:
                        f.timer = False
                f.staged = f.after = drop
                drop('initial')
                f.primary['perform']('apply')
                self.assertEqual(f.effects, EFFECTS[:(['initial'] + EFFECTS + ['committed']).index(point)])
                self.assertEqual(f.reconciled, [False])
                f.lost()
                self.assertEqual(f.release_count, 1)
                self.assertIn('rescue-end', f.events)

    def test_failure_after_commit_is_cleanup_only(self):
        f = Fixture()
        def interrupted():
            raise OSError("open interrupted")
        f.primary['open53'] = interrupted
        with self.assertRaises(OSError):
            f.primary['perform']('apply')
        self.assertEqual(f.reconciled, [True])
        self.assertNotIn('released', f.events)
        f.lost()
        f.primary['perform']('postapply')
        self.assertEqual(f.reconciled, [True, True])
        self.assertEqual(f.release_count, 1)
        self.assertEqual(f.effects, EFFECTS)

    def test_normal_watch_completion(self):
        f = Fixture()
        f.primary['perform']('apply')
        self.assertEqual(f.effects, EFFECTS)
        self.assertIn('committed', f.events)
        f.watch['os'].environ.update(SERVICE_RESULT='success', EXIT_CODE='exited', EXIT_STATUS='0')
        f.lost()
        self.assertEqual(f.reconciled, [])
        self.assertEqual(f.release_count, 1)
        self.assertEqual(list(f.events)[-2:], ['rescue-start', 'rescue-end'])

    def test_reject_drift_and_duplicate_adaptation(self):
        for source in (None, adapt(SAMPLE), SAMPLE.replace(' bind55(line)', ' pass'),
                       SAMPLE + '\n ncheck(guard())\n'):
            with self.assertRaises(ValueError):
                adapt(source)


if __name__ == '__main__':
    unittest.main()
