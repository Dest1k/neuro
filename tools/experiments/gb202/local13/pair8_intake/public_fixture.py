"""Run pre-arm checks on public, fictional inputs without the operator bundle."""
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile


def main():
    here = Path(__file__).resolve().parent
    original = (here.parent / "pair8" / "site.inc").read_text()
    build = runpy.run_path(str(here / "assemble.py"))
    with tempfile.TemporaryDirectory() as work:
        path = Path(work) / "fixture.py"
        path.write_text("SITE=" + repr(build["site"](original)) + "\n")
        subprocess.run([sys.executable, "-IBS", here / "test_intake.py", path], check=True)


if __name__ == "__main__":
    assert __debug__ and sys.flags.isolated and sys.flags.dont_write_bytecode
    main()
