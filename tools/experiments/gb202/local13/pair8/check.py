"""Reproducible checks of the isolated controller, transport, guest and return."""
import hashlib
import tempfile
from pathlib import Path
import runpy
import subprocess
import sys

HERE = Path(__file__).resolve().parent
OLD = HERE.parent/"pair6"
PREV = HERE.parent/"pair7"


def fixture(name, pin):
    raw = (OLD/name).read_bytes()
    if hashlib.sha256(raw).hexdigest() != pin:
        raise ValueError("fixture changed")
    text = raw.decode()
    if name == "test_flow.py":
        once = runpy.run_path(str(HERE/"assemble.py"))["once"]
        text = once(text,"authority64/local13/pair6/bundle","authority64/local13/pair8/bundle")
        text = once(text,"    calls = []",'''    calls = []
    session = runpy.run_path(str(bundle/"session.py"))
    final = dict(closed=False,entry=dict(start=1),opened=dict(at=5),done=dict(at=11),
                 verified=dict(ok=True,stock=True,smoke=True,opened=6,at=10,elapsed_ns=9))
    if fault == "failed-smoke":
        final["unconfirmed"] = dict(reason="smoke")
    opened = []''')
        text = once(text,'        calls.append(name)','''        calls.append(name)
        if name in ("arm","cut","reopen","readback"):
            if name == "arm":
                assert fault != "no-arm"
                out = dict(inv="a"*32)
            if name == "cut":
                assert fault != "no-drain"
                out = dict(gen=pre["gen"],at=2,start=1)
            if name == "reopen":
                opened.append(True)
                assert len(opened) == 1
                out = final
            if name == "readback":
                assert opened
                out = final
            record(dict(result=out))
            return dict(result=out)
        if name == "preview" and fault == "refused-preview":
            raise AssertionError("busy")''')
        text = once(text,'            "wire.py":dict(','''            "session.py":session,
            "wire.py":dict(''')
        text = once(text,"            except AssertionError:","            except (AssertionError,RuntimeError):")
        start = text.index("        assert calls == {")
        end = text.index("        for stage,command",start)
        text = text[:start]+'''        expected = {
            None:"arm cut preview launch grant grant_c status reopen",
            "lost-T":"arm cut preview launch grant reopen cancel status readback",
            "lost-C":"arm cut preview launch grant grant_c reopen cancel status readback",
            "late-clear":"arm cut preview launch grant reopen cancel status readback",
            "cancel-race":"arm cut preview launch reopen cancel status status readback",
            "failed-smoke":"arm cut preview launch grant grant_c status reopen",
            "no-arm":"arm", "no-drain":"arm cut reopen",
            "refused-preview":"arm cut preview reopen",
        }[fault].split()
        assert calls == expected,calls
        if fault in ("no-drain","refused-preview","no-arm"):
            assert not (folder/"attempt.json").exists()
        assert (folder/"window-result.json").exists() == (fault not in ("failed-smoke","no-arm"))
''' + text[end:]
    scope = dict(__file__=str(HERE/name),__name__="isolated")
    exec(compile(text,name,"exec"),scope)
    return scope


def check(root, private, bundle):
    assert __debug__ and sys.flags.isolated and sys.flags.dont_write_bytecode and not sys.flags.no_site
    fixture("check.py","84fa1b1d46f7792b986f023dea755fd78af2c8a8d9052a687deb1f77ff2dce82")["main"](
        root,private,bundle)
    flow = fixture("test_flow.py","4463b8a95d80a0e71d6e09898b89c4ef70720607adf43df86ce5c53b781e0532")
    for failure in (None,"lost-T","lost-C","late-clear","cancel-race","failed-smoke",
                    "no-arm","no-drain","refused-preview"):
        flow["case"](bundle,root,failure)
    # The legacy fixture pins each critical function. Verify the only
    # inserted call separately, restore that exact line for its original pins.
    src = (bundle/"guest.py").read_text()
    match = "def active_local(n,plan):\n window8(n)\n"
    assert src.count(match)==1
    with tempfile.TemporaryDirectory() as tmp:
        prior = Path(tmp)/"prior.py"
        prior.write_text(src.replace(match,"def active_local(n,plan):\n"))
        subprocess.run([sys.executable,"-IB",OLD/"test_edges.py",prior],check=True)
    for script,arg in [(PREV/"test_metrics.py",bundle),
                       (OLD/"test_restore.py",bundle/"guest.py")]:
        subprocess.run([sys.executable,"-IB",script,arg],check=True)
    for script in ("test_front.py","test_boundary.py","test_return.py","test_window.py"):
        subprocess.run([sys.executable,"-IB",HERE/script],check=True)
    auth = runpy.run_path(str(bundle/"authority.py"))
    controller = runpy.run_path(str(bundle/"control.py"))
    assert auth["PAIR"].endswith("-PAIR8-WINDOW1") and controller["REPLY"].endswith("-PAIR8-WINDOW1-READY1")
    assert auth["PAIR"].replace("ASTRA-SOL-","SOL-ASTRA-")+"-READY1" == controller["REPLY"]
    print("PAIR8 WINDOW1 offline checks passed")


if __name__ == "__main__":
    check(*map(Path,sys.argv[1:]))
