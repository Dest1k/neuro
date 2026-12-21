"""Offline regression and synthetic supervisor failure with no guest contact."""
import ast
from hashlib import sha256
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent


def failure(path):
    # Only the direct check and exception handler are run. No imports from SITE.
    outer = ast.parse(path.read_bytes())
    site = ast.literal_eval(outer.body[1].value)
    direct, = [f for f in ast.parse(site).body if getattr(f,"name",None) == "direct"]
    handler = outer.body[-1].body[-1].handlers
    records = []
    history = [("paired",48_241_856),("receive-queue",86_600_274),("sender",135_555_876),
               ("sender",172_280_443),("paired",213_888_928),("paired",250_549_399)]
    ns = dict(record=lambda k,v:records.append((k,v)),now=lambda:3,sample48=None,
              time=SimpleNamespace(monotonic_ns=None),__file__="unit",action="watch",
              paired_window48=lambda *args:(False,history))
    exec(compile(ast.Module(body=[direct],type_ignores=[]),"checked_site","exec"),ns)
    trial = ast.parse("try:\n direct()\nexcept Exception:\n pass")
    trial.body[0].handlers = handler
    try:
        exec(compile(trial,"unit","exec"),ns)
    except SystemExit as exc:
        assert exc.code==1
    else:
        raise AssertionError("accepted stale pair")
    (name,row), = records
    assert name=="fault" and row["reason"]=="AssertionError" and row["series"]==history
    assert row["places"][-1][0]=="direct" and row["places"][-1][1]>0
    assert set(row)=={"at","reason","series","places"}
    print("diagnostic fault and bounded history passed")


if __name__=="__main__":
    assert sys.flags.isolated and sys.flags.dont_write_bytecode and __debug__
    root,private,bundle = map(Path,sys.argv[1:])
    old = HERE.parent/"pair8_transport"
    raw = (old/"check.py").read_bytes()
    assert sha256(raw).hexdigest()=="afbf2341faac62adf5295f170eebd6be5d27f0f3dae964205a4489b980b2fe47"
    source = raw.decode().replace("pair8b/bundle","pair8c/bundle").replace("READY2","READY3")
    ns = dict(__file__=str(HERE/"check.py"),__name__="offline")
    exec(compile(source,"offline","exec"),ns)
    ns["main"](root,private,bundle)
    failure(bundle/"window.py")
    subprocess.run([sys.executable,"-IB",HERE/"test_parallel.py",bundle/"window.py"],check=True)
    subprocess.run([sys.executable,"-IB",old/"test_channel.py",bundle],check=True)
