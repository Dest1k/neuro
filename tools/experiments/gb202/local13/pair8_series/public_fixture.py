"""Replay the passive observations and test a synthetic window offline."""
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile


def main():
    here = Path(__file__).resolve().parent
    original = here.parent / "pair8"
    source = "\n".join(p.read_text() for p in (here.parents[3] / "clock_sockets48.py",
                                              original / "front.py", original / "site.inc"))
    for name in ("pair8_observe", "pair8_front", "pair8_select", "pair8_transition",
                 "pair8_intake", "pair8_series"):
        builder = runpy.run_path(str(here.parent / name / "assemble.py"))
        source = builder["site"](source)
    with tempfile.TemporaryDirectory() as work:
        path = Path(work) / "fixture.py"
        path.write_text("FIXTURE = True\nSITE=" + repr(source) + "\n")
        for test in (here / "test_intake.py", here.parent / "pair8_front" / "test_commit.py",
                     here / "test_boundaries.py"):
            subprocess.run([sys.executable, "-IBS", test, path], check=True)
    subprocess.run([sys.executable, "-IBS", here / "report.py"], check=True)


if __name__ == "__main__":
    assert __debug__ and sys.flags.isolated and sys.flags.dont_write_bytecode
    main()
