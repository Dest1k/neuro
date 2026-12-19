"""Generate the test worker in a clean, separate copy of the measured baseline."""
from hashlib import sha256
from pathlib import Path
import sys

BASE = "c5f35f78398722d74835479b75bac818553f6c62"
HERE = Path(__file__).resolve().parent


def replace(text, old, new):
    if text.count(old) != 1:
        raise ValueError(f"unexpected anchor {old!r}")
    return text.replace(old, new)


def prepare(root):
    worker = root / "native/host/neuro_miner.cpp"
    harness = root / "tools/bench_panel_rate.py"
    header = worker.with_name("exit_barrier.hpp")
    for path, digest in (
        (worker, "ecd57cfc0fdcb04ab4a946678b17c28d749d09e641cd549c12d4a559649398ab"),
        (harness, "083c304f2e5b6f2f85b753afab0f9b52671ea5127ec7a953c41f9bb8043ff4c8"),
    ):
        if (path.resolve() != path or path.stat().st_nlink != 1 or
                sha256(path.read_bytes()).hexdigest() != digest):
            raise ValueError(f"expected original {BASE} source at {path.name}")
    cpp = replace(worker.read_text(), '#include "neuro/mining_cuda.hpp"',
                  '#include "neuro/mining_cuda.hpp"\n#include "exit_barrier.hpp"')
    cpp = replace(cpp, '    std::string device_label = use_cuda',
                  '''#ifdef NEURO_MINER_CUDA
    if (use_cuda && (!compact || !progress || (!batch && !pipe)))
        fail("Expected the compact B/C measurement harness.");
    const int exit_channel = use_cuda ? bc_exit::channel() : -1;
#endif
    std::string device_label = use_cuda''')
    cpp = replace(cpp, '    worker.join();\n    if (timing',
                  '''    worker.join();
#ifdef NEURO_MINER_CUDA
    if (use_cuda && !stats.fatal.load())
        bc_exit::retire(exit_channel, neuro::host::reclaim_idle_cuda_context);
#endif
    if (timing''')
    # Only the benchmark child receives the observer endpoint. Preserve the
    # existing stdin control pipe and include exit time in the wall result.
    py = replace(harness.read_text(), '        with control as writer, subprocess.Popen(\n                cmd,',
                 '''        exit_fd = int(env["NEURO_BC_EXIT_FD"])
        if exit_fd < 3 or str(exit_fd) != env["NEURO_BC_EXIT_FD"]:
            raise ValueError("invalid observer descriptor")
        with control as writer, subprocess.Popen(
                cmd, pass_fds=(exit_fd,),''')
    py = replace(py, '            try:\n                if pipe:',
                 '            try:\n                os.close(exit_fd)\n                if pipe:')
    compile(py, harness.name, 'exec')
    with header.open('xb') as f:
        f.write((HERE / header.name).read_bytes())
    worker.write_text(cpp)
    harness.write_text(py)


if __name__ == "__main__":
    prepare(Path(sys.argv[1]).resolve(strict=True))
