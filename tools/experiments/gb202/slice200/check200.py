"""Verify the assembled controller offline. Never call the operational entry point."""
import ast
import contextlib
from copy import deepcopy
from pathlib import Path
import runpy
import sys
import threading
from types import SimpleNamespace
from unittest.mock import Mock

here = Path(__file__).resolve().parent
sys.path[:0] = [str(here), str(here.parent / "steady192")]
from compose200 import APPLY, SCOPED, SCOPE, compose, digest, read_kit
from check192 import exercise


def step_test(phases):
    # Exercise the actual generated step with one synthetic validated read.
    module = ast.parse(phases)
    cls, = [n for n in module.body if isinstance(n, ast.ClassDef) and n.name == "Phases"]
    method, = [n for n in cls.body if getattr(n, "name", "") == "step"]
    limit, = [n for n in module.body if isinstance(n, ast.Assign)
              and getattr(n.targets[0], "id", "") == "LIMIT_NS"]
    assert ast.literal_eval(limit.value) == 50_000_000

    def require(ok):
        if not ok:
            raise ValueError("invalid step")

    ns = dict(require=require, check=Mock(), deepcopy=deepcopy)
    exec(compile(ast.Module([limit, method], type_ignores=[]), "<step>", "exec"), ns)
    for gap in (49_999_999, 50_000_000, 59_350_304):
        last = 1_000_000_000
        end = last + 17_778_624
        begin = last + gap
        row = dict(at=begin)
        w = SimpleNamespace(phase="body", lock=threading.RLock(), end=end,
                            _pid=1, _generation=1, _last=dict(at=last), samples=1,
                            _read=Mock(return_value=(row, begin, begin + 602_668)),
                            _control=Mock(), max_gap_ns=0, max_read_ns=0, max_strict_gap_ns=0)
        w._control.observe.return_value = "body"
        if gap < ns["LIMIT_NS"]:
            assert ns["step"](w, "body", {}) == "body"
            w._control.observe.assert_called_once()
        else:
            for event in ("body", None):
                try:
                    ns["step"](w, event)
                except ValueError:
                    assert w.phase == "failed"
                else:
                    raise AssertionError("gap or second call was accepted")
            assert w.last_interval_ns == (begin - end, 602_668, gap)
            w._control.observe.assert_not_called()
        w._read.assert_called_once()


def verify(base, out):
    if not __debug__:
        raise ValueError("assertions required")
    files = read_kit(out, digest((out / "SHA256SUMS").read_bytes()))
    assert files == compose(base, out)
    prior = runpy.run_path(str(base / "test_bundle.py"))["build"]
    now = runpy.run_path(str(out / "test_bundle.py"))["build"]
    assert prior("A") == now("A")
    old, new = prior("B"), now("B")
    assert old.keys() == new.keys()
    assert {k for k in old if old[k] != new[k]} == {"release/job.py", "release/post.py"}
    first, second = old["release/job.py"], new["release/job.py"]
    assert second.count(SCOPE.encode()) == second.count(SCOPED.encode()) == 1
    assert second.replace(SCOPE.encode(), b"").replace(SCOPED.encode(), APPLY.encode()) == first
    assert new["release/post.py"] == old["release/post.py"].replace(
        digest(first).encode(), digest(second).encode())
    node, = [n for n in ast.parse(second).body if getattr(n, "name", "") == "controller_interval"]
    ns = dict(contextlib=contextlib, sys=sys)
    exec(compile(ast.Module([node], type_ignores=[]), "<scope>", "exec"), ns)
    old_interval = sys.getswitchinterval()
    for failure in (False, True):
        try:
            with ns["controller_interval"]():
                assert abs(sys.getswitchinterval() - .001) < 1e-8
                step_test(new["release/phases.py"])
                if failure:
                    raise InterruptedError("simulated revocation")
        except InterruptedError:
            assert failure
        assert sys.getswitchinterval() == old_interval
    exercise(new["release/worker25.py"])
    print("B only, scope restored, strict observation boundary retained")


if __name__ == "__main__":
    verify(*(Path(s).resolve() for s in sys.argv[1:]))
