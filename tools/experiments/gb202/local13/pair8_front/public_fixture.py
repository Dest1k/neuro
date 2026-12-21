"""Run just the two admission test suites with public, synthetic inputs."""
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile


def main():
    here = Path(__file__).resolve().parent
    original = here.parent / "pair8"
    source = (original / "front.py").read_text() + "\n" + (original / "site.inc").read_text()
    build = runpy.run_path(str(here / "assemble.py"))["site"]
    with tempfile.TemporaryDirectory() as work:
        path = Path(work) / "fixture.py"
        path.write_text("FIXTURE = True\nSITE=" + repr(build(source)))
        for test in ("test_eligible.py", "test_commit.py"):
            subprocess.run([sys.executable, "-IBS", here / test, path], check=True)


if __name__ == "__main__":
    main()
