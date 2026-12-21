"""Offline regression against the exact bundle with an in-memory transport."""
from hashlib import sha256
from pathlib import Path
import subprocess
import sys


def main(bundle):
    here = Path(__file__).resolve().parent
    old = here.parent / "pair8_observe" / "check.py"
    raw = old.read_bytes()
    assert sha256(raw).hexdigest() == "e1bafdab370c385d84a352be701e73242e7addbda7a78330c25777e9bbf67fd1"
    tests = raw.decode().replace("pair8c/bundle", "pair8f/bundle").replace("READY3", "READY6")
    tests = tests.replace('HERE/"test_parallel.py"', 'HERE.parent/"pair8_observe"/"test_parallel.py"')
    exec(compile(tests, "fixtures", "exec"), dict(__name__="__main__", __file__=str(here / "check.py")))
    for name in ("pair8_front/test_eligible.py", "pair8_front/test_commit.py",
                 "pair8_select/test_preselect.py", "pair8_select/test_supervisor.py",
                 "pair8_transition/test_transition.py"):
        subprocess.run([sys.executable, "-IBS", here.parent / name, bundle / "window.py"], check=True)


if __name__ == "__main__":
    assert __debug__ and sys.flags.isolated and sys.flags.dont_write_bytecode
    main(Path(sys.argv[3]))
