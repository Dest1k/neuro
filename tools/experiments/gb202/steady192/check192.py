"""Offline comparison of the original and extended experiment kits."""

import ast
from pathlib import Path
import runpy
import sys
from types import SimpleNamespace
from unittest.mock import Mock

from_dir = Path(__file__).resolve().parent
sys.path.insert(0, str(from_dir))
from compose192 import compose, digest, read_kit


def verify(base, out):
    if not __debug__:
        raise ValueError("assertions required")
    files = read_kit(out, digest((out / "SHA256SUMS").read_bytes()))
    assert files == compose(base, out)
    assert (base / "package/live19_miner").read_bytes() == (out / "package/live19_miner").read_bytes()
    source = runpy.run_path(str(base / "test_bundle.py"))["build"]
    target = runpy.run_path(str(out / "test_bundle.py"))["build"]
    a, b = target("A"), target("B")
    old_a, old_b = source("A"), source("B")
    assert a == old_a
    assert b.keys() == old_b.keys()
    assert {k for k in b if b[k] != old_b[k]} == {
        "release/job.py", "release/post.py", "release/worker25.py"}
    old_job, job = (d["release/job.py"] for d in (old_b, b))
    assert job == old_job.replace(b"spend=74,exchange=76", b"spend=86,exchange=88").replace(
        b"left58(EARLY58['commit'])>38*NS and left58(EARLY58['spend'])>11*NS",
        b"left58(EARLY58['commit'])>90*NS")
    assert b"client=96,delivered=97,commit=100,done=103" in job
    assert b"alarm=116,released=130,unhold=165,stock=238,report=265" in job
    assert b["release/post.py"] == old_b["release/post.py"].replace(
        digest(old_job).encode(), digest(job).encode())
    assert b["release/worker25.py"] == files["./worker25.py"]
    assert a["release/client.py"] == b["release/client.py"]
    print("control, client, board and recovery unchanged")
    return files


def exercise(raw):
    # Only the extension runs. No worker launch, real timers, or child processes.
    worker = next(obj for obj in ast.parse(raw).body if getattr(obj, "name", "") == "Worker")
    live, start = [next(obj for obj in worker.body if getattr(obj, "name", "") == name)
                   for name in ("_live", "start")]
    index = next(i for i, node in enumerate(start.body) if "self.record('wactive'" in ast.unparse(node))
    assert "self.thread =" in ast.unparse(start.body[index + 3])
    snippet = ast.Module(start.body[index+1:index+3], type_ignores=[])
    for fail in (False, True):
        marks = [0]
        def sleep(seconds):
            assert seconds == .045
            marks.append(marks[-1] + 45_000_000)

        def check():
            if fail and marks[-1] >= 20_000_000_000:
                raise TimeoutError("test revocation")

        def need(value, message):
            if not value:
                raise ValueError(message)

        sim = SimpleNamespace(_check=check, state="warmup", _drive=Mock(return_value=1000),
                              phases=[{}], _ready=Mock())
        env = dict(self=sim, MS=1_000_000, time=SimpleNamespace(sleep=sleep),
                   clock=lambda: marks[-1], need=need)
        exec(compile(ast.Module([live], type_ignores=[]), "<live>", "exec"), env)
        sim._live = lambda ns: env["_live"](sim, ns)
        try:
            exec(compile(snippet, "<steady>", "exec"), env)
        except TimeoutError:
            assert fail and marks[-1] < 20_045_000_000 and not sim._ready.called
        else:
            assert not fail and 70_450_000_000 <= marks[-1] < 70_495_000_000
            assert sim.phases[0]["last_ns"] == marks[-1]
            sim._ready.assert_called_once_with()
        assert sim._drive.call_count == len(marks) - 1
        print("revoked" if fail else "complete", marks[-1], "ns", len(marks) - 1, "grants")


if __name__ == "__main__":
    source, target = (Path(s).resolve() for s in sys.argv[1:])
    exercise(verify(source, target)["./worker25.py"])
