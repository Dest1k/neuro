# SPDX-License-Identifier: MIT
"""Exercise only the compiled watcher with synthetic clock, lock and gate."""
import ast
from pathlib import Path
import re
import runpy
import sys
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

here = Path(__file__).resolve().parent
sys.path[:0] = [str(here), str(here.parent / "slice200")]
from compose225 import BASES, CHANGES, compose, digest, read_kit
from check200 import step_test


def watcher(source):
    node, = [n for n in ast.walk(ast.parse(source))
             if isinstance(n, ast.FunctionDef) and n.name == "watch_gate"]
    return compile(ast.Module([node], type_ignores=[]), "<watcher>", "exec")


def tick(code, phase, elapsed, *, fail=None, stopping=False, delta=(0, 0)):
    ch = SimpleNamespace(lock=threading.RLock(), phase=phase, _last={"at": 200_000_000},
                         _control=SimpleNamespace(delta=delta))
    ch.step = Mock(return_value=phase, side_effect=fail)
    done = Mock()
    done.wait.side_effect = [False, True]
    done.is_set.return_value = stopping
    ns = dict(ch=ch, done=done, protect=Mock(), revoked=threading.Event(), rec=Mock(),
              delivery_ready=Mock(), bt=Mock(return_value=ch._last["at"] + elapsed), err=str)
    exec(code, ns)
    ns["watch_gate"]()
    waits = [round(c.args[0] * 1_000_000_000) for c in done.wait.call_args_list]
    assert waits[0] == 9_000_000
    if stopping:
        ch.step.assert_not_called()
        ns["protect"].assert_not_called()
    else:
        ch.step.assert_called_once_with(drain_clock=ns["bt"] if phase == "draining" else None)
        assert ns["protect"].call_count == int(fail is None)
    assert ns["revoked"].is_set() == (fail is not None)
    assert ns["rec"].call_count == int(fail is not None)
    assert ns["delivery_ready"].notify_all.call_count == int(
        not stopping and fail is None and (phase == "delivered" or
                                         (phase == "finishing" and delta == (1, 1))))
    return waits[1:]


def cases(code):
    assert tick(code, "body", 4_008_713) == [4_991_287]
    assert tick(code, "body", 11_000_000) == [0]
    assert tick(code, "draining", 11_000_000) == [9_000_000]
    assert tick(code, "finishing", 600_000, delta=(1, 1)) == [8_400_000]
    assert tick(code, "finishing", 600_000) == [8_400_000]
    assert tick(code, "delivered", 9_000_000) == [0]
    assert tick(code, "body", 0, fail=ValueError("bad observation")) == []
    assert tick(code, "body", 0, stopping=True) == []


class Cadence(unittest.TestCase):
    def test_synthetic_watcher(self):
        src = """    def watch_gate():
        try:
            while not done.wait(.009):
                with ch.lock:
                    if done.is_set():break
                    phase=ch.step(drain_clock=bt if ch.phase=='draining' else None)
                    if phase=='delivered' or (phase=='finishing' and ch._control.delta==(1,1)):
                        delivery_ready.notify_all()
                protect()
        except BaseException as exc:
            revoked.set()
            rec('observation-error',reason=err(exc),times=getattr(ch,'last_interval_ns',None))
"""
        import textwrap
        self.assertEqual(tick(watcher(textwrap.dedent(src)), "body", 4_008_713), [9_000_000])
        for before, after in CHANGES:
            self.assertEqual(src.count(before), 1)
            src = src.replace(before, after)
        cases(watcher(textwrap.dedent(src)))


def verify(width, base, out):
    manifest = digest((out / "SHA256SUMS").read_bytes())
    original = read_kit(base, BASES[width])
    current = read_kit(out, manifest)
    assert current == compose(base, out, width)
    assert current.keys() == original.keys()
    assert {k for k in current if original[k] != current[k]} == {"./build81.py", "./session81.py"}
    prior, now = [runpy.run_path(str(p / "test_bundle.py"))["build"] for p in (base, out)]
    checks = set()
    for leg in "AB":
        old, new = prior(leg), now(leg)
        assert old.keys() == new.keys()
        assert {k for k in new if new[k] != old[k]} == {"release/job.py", "release/post.py"}
        first, second = old["release/job.py"], new["release/job.py"]
        changed = first
        for before, after in CHANGES:
            assert changed.count(before.encode()) == 1
            changed = changed.replace(before.encode(), after.encode())
        def check_id(job):
            return re.search(rb"^CHECKS26='([a-f0-9]{64})'", job, re.M)[1]
        assert changed.replace(check_id(first), check_id(second)) == second
        assert new["release/post.py"] == old["release/post.py"].replace(
            digest(first).encode(), digest(second).encode())
        checks.add(check_id(second))
        cases(watcher(second))
        step_test(new["release/phases.py"])
    assert len(checks) == 1
    print(width, manifest, "unchanged workers and strict limits, verified both legs")
    return checks.pop()


if __name__ == "__main__":
    if len(sys.argv) == 1:
        unittest.main()
    else:
        a, b, c, d = (Path(s).resolve() for s in sys.argv[1:])
        assert verify(16, a, b) == verify(32, c, d)
