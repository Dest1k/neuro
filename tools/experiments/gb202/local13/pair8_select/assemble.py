"""Reproduce the accepted READY4 baseline and add one passive pre-arm selection."""
import ast
import json
from hashlib import sha256
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
BASE = "00d80d53f39583ed53004e1a93a404e436d2e0f09c92b6394e856629be89c6da"


def sha(data):
    return sha256(data).hexdigest()


def read(path, pin):
    assert path.resolve(strict=True) == path and path.is_file()
    data = path.read_bytes()
    assert sha(data) == pin
    return data


def once(src, old, new, n=1):
    assert src.count(old) == n
    return src.replace(old, new)


def site(src):
    assert "def preselect(" not in src
    updated = src + "\n" + (HERE / "preselect.inc").read_text()
    compile(updated, "checked_site", "exec")
    return updated


def window(src, label):
    assert label.endswith("window4")
    src = once(src, label, label[:-1]+"5", 2)
    old = ast.literal_eval(ast.parse(src).body[1].value)
    src = once(src, "SITE="+repr(old), "SITE="+repr(site(old)))
    src = supervisor(src)
    marker = '        if hasattr(exc,"front_history"):'
    return once(src, marker, '''        if hasattr(exc,"selection_history"):
            failure["selection"] = exc.selection_history
''' + marker)


def supervisor(src):
    # The entire original intake follows the observation. No prior socket
    # list crosses the boundary and only the old explicit go may commit.
    marker = '    reader = scope["intake"](plan)'
    src = once(src, marker, '''    assert have("rehearsed") and not have("go")
    scope["identities"]()
    samples = scope["preselect"](plan["created"])
    record("selection",dict(samples=samples))
    require_active()
    assert not have("go")
''' + marker)
    edge = '    assert have("rehearsed") and now()-plan["created"] < 15*NS'
    src = once(src, edge, '    require_active()\n    assert not have("go")\n' + edge)
    return src


def build(root, private, destination):
    assert __debug__ and sys.flags.isolated and sys.flags.dont_write_bytecode
    previous = private.parent/"pair8d"/"bundle"
    meta = json.loads(read(previous/"manifest.json", BASE))
    read(private/"binding.json", meta["inputs"])
    units = {name:read(previous/name,pin) for name,pin in meta["files"].items()}
    ctrl = once(units["control.py"], b"PAIR8-WINDOW1-READY4", b"PAIR8-WINDOW1-READY5")
    ctrl = once(ctrl, b"authority64/local13/pair8d", b"authority64/local13/pair8e")
    units["control.py"] = once(ctrl, b"local13-pair8-window4", b"local13-pair8-window5")
    old = units["window.py"].decode()
    label, = (ast.literal_eval(node.value) for node in ast.parse(old).body
              if isinstance(node, ast.Assign) and len(node.targets)==1
              and getattr(node.targets[0], "id", None)=="UNIT")
    units["window.py"] = window(old, label).encode()
    units["guest.py"] = once(units["guest.py"], label.encode(), (label[:-1]+"5").encode())
    for name,data in units.items():
        compile(data,name,"exec")
    meta.update(schema="local13-pair8-window5",files={k:sha(v) for k,v in units.items()})
    units["manifest.json"] = json.dumps(meta,sort_keys=True).encode()
    destination.mkdir(mode=0o700)
    for name,data in units.items():
        with (destination/name).open("xb") as out:
            out.write(data)
    print("PAIR8 READY5", sha(units["manifest.json"]), "guest",sha(units["guest.py"]),
          "window",sha(units["window.py"]))


if __name__=="__main__":
    build(*map(Path,sys.argv[1:]))
