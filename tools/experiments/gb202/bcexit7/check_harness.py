"""Check the two real launcher modes using a CPU stub in place of the miner."""
import os
from pathlib import Path
import select
import subprocess as sp
import sys
import tempfile
import time

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
from bct_identity import Trial
from observer import ExitBarrier

# The stub omits work, journal and rates on purpose. The ordinary measurement
# parser must reject that result even with a successful exit exchange.
PARENT = """
from contextlib import contextmanager
import runpy, sys
m = runpy.run_path(sys.argv[1])['measure']
@contextmanager
def local(listener, proc, wallet, deadline):
    print(proc.pid, flush=True)
    if input() != 'go':
        raise ValueError('bad barrier')
    yield
    if proc.returncode != 0:
        raise RuntimeError('stub failed')
m.__globals__['notify'] = local
c = sys.argv[3] == 'C'
try:
    m(sys.argv[2], 6, 0, 5120, rows=1536, compact=True, warmup=2,
      batch=not c, controlled=c, pipe=c)
except RuntimeError as err:
    if 'expected unchanged profile and separate nonempty journal' not in str(err):
        raise
else:
    raise RuntimeError('unmeasured sample accepted')
"""

STUB = r"""
#include "exit_barrier.hpp"
#include <string>
#include <unistd.h>
int main(int argc, char** argv) {
    bool pipe = false;
    for (int i = 1; i < argc; ++i) pipe |= std::string(argv[i]) == "--inference-pipe";
    int fd = bc_exit::channel();
    char c;
    if (pipe && (read(0, &c, 1) != 1 || c != 'N')) return 3;
    bc_exit::retire(fd, []{});
}
"""


def wait(fd):
    if not select.select([fd], [], [], 3)[0]:
        raise TimeoutError("launcher stalled")


def test(tool, probe, mode):
    b = ExitBarrier()
    fd = b.child.fileno()
    env = dict(os.environ, NEURO_BC_EXIT_FD=str(fd), CUDA_VISIBLE_DEVICES="")
    job = None
    try:
        with sp.Popen([sys.executable, "-IBS", "-c", PARENT, tool, probe, mode],
                      pass_fds=(fd,), env=env, stdin=sp.PIPE, stdout=sp.PIPE) as p:
            b.child.close()
            wait(p.stdout)
            pid = int(p.stdout.readline())
            job = Trial(p.pid, os.getuid(), probe, sys.executable, Path("/proc/self/cgroup").read_bytes())
            job.observe(0, pid)
            job.observe(0, pid)
            p.stdin.write(b"go\n")
            p.stdin.flush()
            wait(b.monitor)
            b.before_sample()
            if not b.requested:
                wait(b.monitor)
                b.before_sample()
            job.observe(0, None)
            b.after_sample(job, lambda: None, time.monotonic_ns() + 300_000_000, True)
            b.require_release()
            p.communicate(timeout=3)
            if p.returncode != 0:
                raise RuntimeError("parent failed")
            try:
                job.finish(p.returncode, True, True, False)
            except RuntimeError as e:
                if str(e) != "unconfirmed exit":
                    raise
            else:
                raise RuntimeError("missing results credited")
    finally:
        b.close()
        if job and not job.closed:
            job.parent.close()
            if job.worker:
                job.worker.close()
    print(mode, "exit channel passed, absent journal refused")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        probe = Path(tmp) / "probe"
        sp.run(["c++", "-std=c++17", "-I", HERE, "-x", "c++", "-", "-o", probe],
               input=STUB, text=True, check=True)
        for mode in ("B", "C"):
            test(Path(sys.argv[1]).resolve(strict=True), probe, mode)
