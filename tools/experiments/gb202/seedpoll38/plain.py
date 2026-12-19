"""Re-link existing CPU checks without SEEDPATH37 hooks (Linux, CMake Unix Makefiles)."""

import shlex
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "seedpath37"))
from fixture import SEED, patched


def check(build):
    out = build / "plain"
    out.mkdir(exist_ok=False)
    seed = out / "seed.cpp"
    seed.write_text(
        patched(Path("native/pearl/pearl_input.cpp"), SEED / "adapter.patch")
    )
    (out / "poll.cpp").write_text(patched(seed, HERE / "poll.patch"))
    (out / "reset.inc").write_bytes((SEED / "reset.inc").read_bytes())
    cmake = build / "CMakeFiles"
    flags_file = cmake / "seedpoll38_on.dir/flags.make"
    flags = [
        arg
        for line in flags_file.read_text().splitlines()
        if line.startswith(("CXX_INCLUDES = ", "CXX_FLAGS = "))
        for arg in shlex.split(line.split("=", 1)[1])
    ]
    compiler = shlex.split((cmake / "seedpoll38_on.dir/link.txt").read_text())[0]
    subprocess.run(
        [compiler, *flags, "-c", "plain/poll.cpp", "-o", "plain/poll.o"],
        cwd=build,
        check=True,
    )
    export = (
        "CMakeFiles/seedpath37_export.dir/tools/experiments/gb202/zeroseed55/export.c.o"
    )
    for test in ("neuro_mining_job_test", "neuro_miner_engine_test"):
        link = shlex.split((cmake / f"{test}.dir/link.txt").read_text())
        if any("--wrap" in token for token in link):
            raise ValueError("unexpected link wrapper")
        link = [x for x in link if not x.startswith("-Wl,--dependency-file=")]
        i = link.index("-o")
        binary = f"plain/{test}"
        subprocess.run(
            [*link[:i], "plain/poll.o", export, "-o", binary, *link[i + 2 :]],
            cwd=build,
            check=True,
        )
        symbols = subprocess.check_output(["nm", "-C", binary], cwd=build, text=True)
        if "seedpath37_" in symbols or "neuro_zero_seed55" not in symbols:
            raise ValueError("wrong adapter")
        subprocess.run([binary], cwd=build, timeout=55, check=True)


if __name__ == "__main__":
    check(Path(sys.argv[1]))
