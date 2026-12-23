# SPDX-License-Identifier: MIT
"""Offline BCEXIT7 exercise with real process identities and simulated board samples."""
import hashlib
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import time

here = Path(__file__).resolve().parent
Trial = runpy.run_path(str(here.parent / "bct_identity.py"))["Trial"]
Barrier = runpy.run_path(str(here.parent / "bcexit7/observer.py"))["ExitBarrier"]
cut = sys.argv[2:] == ["cut138"]
verify = runpy.run_path(str((here.parent / "cut138" if cut else here) / "verify.py"))
need = verify["need"]
clock = time.monotonic_ns


def exercise(directory):
    build = Path(sys.argv[1]).resolve(strict=True)
    host = build / ("cut138_host" if cut else "burst137_host")
    data = host.read_bytes()
    need(b"BUFFER17_FAULT\x00" in data and b"--isolated-pair\x00" not in data and
         "NEURO_ENABLE_CUDA:BOOL=OFF" in (build / "CMakeCache.txt").read_text().splitlines(),
         "only a host build")
    parent = [sys.executable, "-IBS", here / "parent.py", "--simulate-cut" if cut else "--simulate", host,
              hashlib.sha256(data).hexdigest(), directory / "pair", *(("16", "1") if cut else ("1", "16"))]
    barrier = Barrier()
    fd = barrier.child.fileno()
    env = dict(PATH=os.environ["PATH"], RAYON_NUM_THREADS="2", CUDA_VISIBLE_DEVICES="",
               NEURO_BC_EXIT_FD=str(fd))
    start = clock()
    until = start + 7_500_000_000

    def deadline():
        need(clock() < until, "parent timeout")

    try:
        with subprocess.Popen(parent, env=env, pass_fds=(fd,), stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE) as proc:
            barrier.child.close()
            trial = Trial(proc.pid, os.getuid(), host, sys.executable, Path("/proc/self/cgroup").read_bytes())
            family = Path(f"/proc/{proc.pid}/task/{proc.pid}/children")
            while not barrier.released:
                deadline()
                barrier.before_sample()
                children = family.read_text().split()
                need(len(children) <= 1, "too many workers")
                if barrier.requested:
                    trial.observe(0, None)
                elif children:
                    pid = int(children[0])
                    if trial.worker is not None or os.path.samefile(f"/proc/{pid}/exe", host):
                        trial.observe(0, pid)
                barrier.after_sample(trial, deadline, until, barrier.requested)
                time.sleep(0.005)
            out, err = proc.communicate(timeout=2)
            barrier.require_release()
            deadline()
            need(not err and proc.returncode == 0, (proc.returncode, err))
            params = dict(width=16, prefix=1) if cut else dict(widths=(1, 16))
            result = verify["check"](out, pid=trial.worker.pid, start_ns=start, end_ns=clock(),
                                     model=True, **params)
            trial.finish(proc.returncode, trial.absent, trial.worker.exited(), result["backend"] == "host-model")
            print("CUT138" if cut else "BURST137", "CPU transport OK, one live parent and child, pidfd, observer exit, host trace")
    finally:
        barrier.close()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="burst137-") as tmp:
        exercise(Path(tmp).resolve())
