"""Invalid bounds must stop startup, even when no profile exists."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile


def check(exe):
    env = dict(os.environ, NEURO_MAX_ATTEMPTS="", NEURO_MAX_SECONDS="")
    with tempfile.TemporaryDirectory() as work:
        for name, upper in (("NEURO_MAX_SECONDS", 120), ("NEURO_MAX_ATTEMPTS", 100000)):
            for value in ("", "1", str(upper), "0", "-1", " 2", "7s", str(upper + 1), "9" * 24):
                run = subprocess.run([exe, "--config", "nonexistent.json"], cwd=work,
                                     env={**env, name: value}, stdin=subprocess.DEVNULL,
                                     capture_output=True, timeout=4)
                invalid = value not in ("", "1", str(upper))
                if run.returncode != 2 or (name.encode() in run.stderr) != invalid:
                    raise RuntimeError(f"incorrect startup validation for {name} with {value!r}")
        if list(Path(work).iterdir()):
            raise RuntimeError("an invalid launch created a file")


if __name__ == "__main__":
    check(Path(sys.argv[1]).resolve(strict=True))
