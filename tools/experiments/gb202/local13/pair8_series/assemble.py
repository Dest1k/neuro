"""Build the separate READY8 namespace for review, retaining both decisive checks."""
import ast
import json
from pathlib import Path
import runpy
import sys

HERE = Path(__file__).resolve().parent
BASE = "02d014e9f3212f4d8e18e15c4a270c5a97ac37acd7c7ffc5e0c49d46946390c2"
helpers = runpy.run_path(str(HERE.parent / "pair8_select" / "assemble.py"))
once, read, sha = (helpers[k] for k in ("once", "read", "sha"))


def site(source):
    # Before go no intake result can attest to live socket ownership at commit.
    # Keep both observations in cut_and_drain byte for byte.
    old = " ncheck(rules({},scope),True)\n direct()\n return scope"
    new = " ncheck(rules({},scope),True)\n return scope"
    updated = once(source, old, new)
    cut = "def cut_and_drain("
    assert source.count(cut) == 1
    assert source.split(cut, 1)[1] == updated.split(cut, 1)[1]
    functions = {n.name: n for n in ast.parse(updated).body if isinstance(n, ast.FunctionDef)}
    calls = [node for node in ast.walk(functions["cut_and_drain"])
             if isinstance(node, ast.Call) and getattr(node.func, "id", None) == "direct"]
    assert len(calls) == 2
    compile(updated, "checked_site", "exec")
    return updated


def build(root, private, destination):
    assert __debug__ and sys.flags.isolated and sys.flags.dont_write_bytecode
    previous = private.parent / "pair8g" / "bundle"
    meta = json.loads(read(previous / "manifest.json", BASE))
    assert meta["schema"] == "local13-pair8-window7"
    read(private / "binding.json", meta["inputs"])
    units = {name: read(previous / name, pin) for name, pin in meta["files"].items()}
    ctrl = once(units["control.py"], b"PAIR8-WINDOW1-READY7", b"PAIR8-WINDOW1-READY8")
    ctrl = once(ctrl, b"authority64/local13/pair8g", b"authority64/local13/pair8h")
    units["control.py"] = once(ctrl, b"local13-pair8-window7", b"local13-pair8-window8")
    tree = ast.parse(units["window.py"])
    label, = (ast.literal_eval(node.value) for node in tree.body
              if isinstance(node, ast.Assign) and len(node.targets) == 1
              and getattr(node.targets[0], "id", None) == "UNIT")
    assert label.endswith("window7")
    for name, count in (("window.py", 2), ("guest.py", 1)):
        units[name] = once(units[name], label.encode(), (label[:-1] + "8").encode(), count)
    previous_site = ast.literal_eval(tree.body[1].value)
    units["window.py"] = once(units["window.py"], ("SITE=" + repr(previous_site)).encode(),
                              ("SITE=" + repr(site(previous_site))).encode())
    for name, data in units.items():
        compile(data, name, "exec")
    meta.update(schema="local13-pair8-window8", files={k: sha(v) for k, v in units.items()})
    units["manifest.json"] = json.dumps(meta, sort_keys=True).encode()
    destination.mkdir(mode=0o700)
    for name, data in units.items():
        with (destination / name).open("xb") as out:
            out.write(data)
    print("PAIR8 READY8", sha(units["manifest.json"]), "guest", sha(units["guest.py"]),
          "window", sha(units["window.py"]))


if __name__ == "__main__":
    build(*map(Path, sys.argv[1:]))
