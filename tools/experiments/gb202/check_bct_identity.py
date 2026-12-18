"""Finite local check of the BCT child-exit guard. Linux, no GPU or network."""
import os
from pathlib import Path
import subprocess
import sys
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bct_identity import Trial, Identity

CHILD = "/usr/bin/cat"
SUPERVISOR = """
import subprocess
with subprocess.Popen(['/usr/bin/cat'], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL) as p:
    print(p.pid, flush=True)
    input()
    p.stdin.close()
    if p.wait(timeout=2) != 0:
        raise RuntimeError("child failed")
"""


def reject(call):
    try:
        call()
    except (OSError, RuntimeError):
        return
    raise AssertionError("incorrectly admitted")


def exercise():
    uid = os.getuid()
    group = Path("/proc/self/cgroup").read_bytes()
    with subprocess.Popen([sys.executable, "-IBS", "-c", SUPERVISOR], stdout=subprocess.PIPE,
                          stdin=subprocess.PIPE, text=True) as p:
        pid = int(p.stdout.readline())
        trial = Trial(p.pid, uid, CHILD, sys.executable, group)
        # Negative cases are injected into the checker, never into a live observer.
        reject(lambda: trial.observe(1, pid))
        reject(lambda: Identity(pid, p.pid, uid, sys.executable, group))
        reject(lambda: Identity(pid, p.pid + 1, uid, CHILD, group))
        reject(lambda: Identity(pid, p.pid, uid + 1, CHILD, group))
        reject(lambda: Identity(pid, p.pid, uid, CHILD, group + b"x"))
        with patch("os.open", side_effect=FileNotFoundError()):
            reject(lambda: trial.observe(0, pid))
        trial.observe(0, None)
        trial.observe(0, pid)
        trial.observe(0, pid)
        reject(lambda: trial.observe(0, pid + 1))
        with patch.object(Path, "read_text", side_effect=FileNotFoundError()):
            reject(lambda: trial.observe(0, pid))
        reject(lambda: trial.finish(0, True, True, True))
        p.communicate(input="\n", timeout=4)
        reject(lambda: trial.worker.live(pid))
        reject(lambda: trial.observe(0, pid))
        reject(lambda: trial.finish(0, True, True, True))
        trial.observe(0, None)
        reject(lambda: trial.observe(0, pid))
        for args in [(1, True, True, True), (0, False, True, True),
                     (0, True, False, True), (0, True, True, False)]:
            reject(lambda: trial.finish(*args))
        trial.finish(p.returncode, True, True, True)
        reject(lambda: trial.finish(0, True, True, True))


if __name__ == "__main__":
    for _ in range(6):
        exercise()
    print("Six simulated parent/worker lifecycles passed.")
