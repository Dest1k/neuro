"""Finite local regression for a B/C service reporting competing failures."""

from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import subprocess
import sys
import threading
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bct_failure import FirstFailure
from bct_identity import Trial
from check_bct_identity import CHILD, SUPERVISOR


def check_codes():
    for tag, expected in zip(("demand", "local", "board", "latched", "revoked",
                              "thermal gap", "lease expired", "phase deadline",
                              "command budget", "postspawn", "telemetry stalled",
                              "external limit", "local entry lost", "control stalled"),
                             range(80, 94), strict=True):
        f = FirstFailure()
        assert f.code is None and f.abort(tag) == expected
        assert f.latch("sample", RuntimeError("query")) == expected
    cases = [
        ("sample", "query", 94), ("sample", "owner", 95),
        ("sample", "foreign context", 96), ("sample", "foreign transition", 97),
        ("sample", "stock context", 98), ("sample", "contexts storage", 99),
        ("context_write", "", 99), ("sample", "telemetry storage", 100),
        ("sample", "NVML query", 101), ("sample", "thermal or VRAM", 102),
        ("sample", "headroom", 103), ("sample", "thermal data", 104),
        ("sample", "thermal protection", 105), ("sample", "lost thermal plateau", 106),
        ("identity", "unexpected device", 107), ("identity", "context reappeared", 108),
        ("identity", "dead before pin", 109), ("identity", "foreign worker", 110),
        ("identity", "identity changed", 111), ("identity", "pidfd failure", 112),
        ("sample", "other", 82), ("identity", "other", 122),
        ("local", "local connection", 124), ("local", "other", 81),
        ("launch", "other", 125), ("other", "other", 123),
    ]
    for stage, reason, expected in cases:
        f = FirstFailure()
        assert f.latch(stage, RuntimeError(reason)) == expected
        assert f.abort("latched") == f.abort("board") == f.publish(71) == expected
        assert f.code == expected


def check_pidfd():
    # Keep the interpreter alive while its only child exits, so late samples
    # exercise the worker and parent checks independently.
    wrapper = SUPERVISOR + "\nprint('reaped', flush=True)\ninput()\n"
    with subprocess.Popen([sys.executable, "-IBS", "-c", wrapper], text=True,
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE) as parent:
        pid = int(parent.stdout.readline())
        trial = Trial(parent.pid, os.getuid(), CHILD, sys.executable,
                      Path("/proc/self/cgroup").read_bytes())

        def expect(code, sample):
            state = FirstFailure()
            try:
                trial.observe(0, sample)
            except (OSError, RuntimeError) as exc:
                assert state.latch("identity", exc, trial) == code
                assert state.abort("latched") == code
            else:
                raise AssertionError("invalid sample was accepted")

        trial.observe(0, pid)
        trial.observe(0, pid)
        expect(117, pid + 1)
        with patch.object(Path, "read_text", side_effect=FileNotFoundError()):
            expect(115, pid)
        with patch.object(trial.parent, "live", return_value=None):
            with patch.object(Path, "read_text", side_effect=ProcessLookupError()):
                expect(119, pid)
        parent.stdin.write("\n")
        parent.stdin.flush()
        assert parent.stdout.readline().strip() == "reaped"
        expect(117, pid)
        parent.communicate(input="\n", timeout=4)
        expect(113, pid)
        trial.observe(0, None)
        expect(108, pid)
        assert trial.observed == 2
        trial.finish(parent.returncode, True, True, True)


def check_races():
    def contender(state, barrier, code):
        barrier.wait(timeout=5)
        return state.publish(code)

    with ThreadPoolExecutor(max_workers=4) as pool:
        for i in range(100):
            barrier = threading.Barrier(4)
            state = FirstFailure()
            if i % 2:
                state.latch("sample", RuntimeError("query"))
            codes = (80, 81, 117, 71)
            futures = [pool.submit(contender, state, barrier, code) for code in codes]
            assert {f.result(timeout=6) for f in futures} == {state.code}
            assert state.code in ((94,) if i % 2 else codes)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("assertions required")
    check_codes()
    check_pidfd()
    check_races()
    print("PASS. Direct exits, first recorded failure, late process samples, 100 races.")
