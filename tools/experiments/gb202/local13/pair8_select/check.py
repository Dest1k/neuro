"""Reproduce the sealed bundle and run all checks without an SSH channel."""
from pathlib import Path
from hashlib import sha256
import subprocess
import sys


def main(bundle):
    here = Path(__file__).resolve().parent
    old = here.parent/"pair8_observe"/"check.py"
    raw = old.read_bytes()
    assert sha256(raw).hexdigest()=="e1bafdab370c385d84a352be701e73242e7addbda7a78330c25777e9bbf67fd1"
    tests = raw.decode().replace("pair8c/bundle","pair8e/bundle").replace("READY3","READY5")
    tests = tests.replace('HERE/"test_parallel.py"', 'HERE.parent/"pair8_observe"/"test_parallel.py"')
    exec(compile(tests,"fixtures","exec"),dict(__name__="__main__",__file__=str(here/"check.py")))
    for test in (here.parent/"pair8_front"/"test_eligible.py", here.parent/"pair8_front"/"test_commit.py",
                 here/"test_preselect.py", here/"test_supervisor.py"):
        subprocess.run([sys.executable,"-IBS",test,bundle/"window.py"],check=True)


if __name__=="__main__":
    assert __debug__ and sys.flags.isolated and sys.flags.dont_write_bytecode
    main(Path(sys.argv[3]))
