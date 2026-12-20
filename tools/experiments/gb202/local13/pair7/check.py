"""Verify the PAIR7 bundle offline with the same closed trace and failure fixtures."""
import hashlib
from pathlib import Path
import runpy
import sys
import subprocess

HERE = Path(__file__).resolve().parent
BASE = HERE.parent/"pair6"


def fixture(name, pin):
    raw = (BASE/name).read_bytes()
    if hashlib.sha256(raw).hexdigest() != pin:
        raise ValueError("fixture changed")
    # Keep the same assertions, but point the test's temporary store and
    # offline reconstruction at this version.
    text = raw.decode()
    if name == "test_flow.py":
        assert text.count("authority64/local13/pair6/bundle") == 1
        text = text.replace("authority64/local13/pair6/bundle","authority64/local13/pair7/bundle")
    scope = dict(__file__=str(HERE/name),__name__="isolated")
    exec(compile(text,name,"exec"),scope)
    return scope


def check(root, private, bundle):
    assert __debug__ and sys.flags.isolated and sys.flags.dont_write_bytecode and not sys.flags.no_site
    fixture("check.py","84fa1b1d46f7792b986f023dea755fd78af2c8a8d9052a687deb1f77ff2dce82")["main"](
        root,private,bundle)
    flow = fixture("test_flow.py","4463b8a95d80a0e71d6e09898b89c4ef70720607adf43df86ce5c53b781e0532")
    for failure in (None,"lost-T","lost-C","late-clear","cancel-race","lost-smoke"):
        flow["case"](bundle,root,failure)
    for script,arg in [(HERE/"test_metrics.py",bundle),(BASE/"test_edges.py",bundle/"guest.py"),
                       (BASE/"test_restore.py",bundle/"guest.py")]:
        subprocess.run([sys.executable,"-IB",script,arg],check=True)
    reference = runpy.run_path(str(HERE/"reference.py"))
    preflight = runpy.run_path(str(bundle/"preflight.py"))
    monitor = preflight["_pinned"](bundle/"monitor.py",preflight["MONITOR"])
    assert monitor.count(reference["BINARY"].encode()) == 1
    assert b"livect10/read-monitor.py" not in (bundle/"preflight.py").read_bytes()
    auth = runpy.run_path(str(bundle/"authority.py"))
    controller = runpy.run_path(str(bundle/"control.py"))
    assert auth["PAIR"].endswith("-PAIR7") and controller["REPLY"].endswith("-PAIR7-READY1")
    assert auth["PAIR"].replace("ASTRA-SOL-","SOL-ASTRA-")+"-READY1" == controller["REPLY"]
    print("PAIR7 assembly, local monitor, guest, one-shot controller and independent recovery verified offline")


if __name__ == "__main__":
    check(*map(Path,sys.argv[1:]))
