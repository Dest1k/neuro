"""One bounded pre-commit observation using the preceding approved bundle."""
import ast
import json
from hashlib import sha256
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
BASE = "abb3aeee5c5e6c25a5a61d4f1be9d9e05d5d00e8c9670696b53a3be615b2dbce"


def sha(data):
    return sha256(data).hexdigest()


def read(path, pin):
    assert path.resolve(strict=True) == path and path.is_file()
    data = path.read_bytes()
    assert sha(data) == pin
    return data


def once(src, old, new, n=1):
    assert src.count(old) == n
    return src.replace(old,new)


def site(src):
    src = once(src,"def _snapshot(raw, address, pid, prior):",
               "def _snapshot(raw, address, pid, prior, pending=None):")
    old = "        sent, received, acked = (_number(_field(fields,k)) for k in"
    src = once(src,old,'''        if pending is not None:
            _need(prior is None and state == "ESTAB")
            counters = ("bytes_sent","bytes_received","bytes_acked")
            sent0, received0, acked0 = (_field(fields,k,True) for k in counters)
            if sent0 is None and acked0 is None:
                _need(received0 is None or _number(received0) > 0)
                pending.add(peer)
                continue
'''+old)
    src = once(src,"    _need(len(values) == 1)",'''    if len(values) != 1 and key in ("bytes_sent","bytes_received","bytes_acked"):
        failure = ValueError("unverified response counter")
        failure.counter = [key,len(values)]
        raise failure
    _need(len(values) == 1)''')
    src = once(src,"def cut_and_drain(plan,scope):",
               (HERE/"eligible.inc").read_text()+"\ndef cut_and_drain(plan,scope,go):")
    src = once(src,"  prior=connections()","  prior=eligible_front(watcher,count,go)")
    src = once(src,"  begin=commit(len(prior))",
               "  assert 0 <= now()-go < 3_250_000_000\n  begin=commit(len(prior))")
    compile(src,"checked_site","exec")
    return src


def window(src):
    src = once(src,"runtime-window3","runtime-window4",2)
    old = ast.literal_eval(ast.parse(src).body[1].value)
    src = once(src, "SITE="+repr(old),"SITE="+repr(site(old)))
    src = once(src,'scope["cut_and_drain"](plan,reader)',
               'scope["cut_and_drain"](plan,reader,read("go")["at"])')
    marker = '        if hasattr(exc,"pair_history"):'
    return once(src,marker,'''        if hasattr(exc,"front_history"):
            failure["snapshots"] = exc.front_history
        if hasattr(exc,"counter"):
            failure["counter"] = exc.counter
'''+marker)


def build(root, private, destination):
    assert __debug__ and sys.flags.isolated and sys.flags.dont_write_bytecode
    previous = private.parent/"pair8c"/"bundle"
    meta = json.loads(read(previous/"manifest.json",BASE))
    read(private/"binding.json",meta["inputs"])
    units = {name:read(previous/name,pin) for name,pin in meta["files"].items()}
    ctrl = once(units["control.py"],b"PAIR8-WINDOW1-READY3",b"PAIR8-WINDOW1-READY4")
    ctrl = once(ctrl,b"authority64/local13/pair8c",b"authority64/local13/pair8d")
    units["control.py"] = once(ctrl,b"local13-pair8-window3",b"local13-pair8-window4")
    units["window.py"] = window(units["window.py"].decode()).encode()
    units["guest.py"] = once(units["guest.py"],b"runtime-window3",b"runtime-window4")
    for name,data in units.items():
        compile(data,name,"exec")
    meta.update(schema="local13-pair8-window4",files={k:sha(v) for k,v in units.items()})
    units["manifest.json"] = json.dumps(meta,sort_keys=True).encode()
    destination.mkdir(mode=0o700)
    for name,data in units.items():
        with (destination/name).open("xb") as out:
            out.write(data)
    print("PAIR8 READY4",sha(units["manifest.json"]),"guest",sha(units["guest.py"]),
          "window",sha(units["window.py"]))


if __name__ == "__main__":
    build(*map(Path,sys.argv[1:]))
