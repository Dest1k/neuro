"""Reproduce READY5 and change only passive selection and version identifiers."""
import ast
import json
from pathlib import Path
import runpy
import sys

HERE = Path(__file__).resolve().parent
OLD = HERE.parent / "pair8_select"
BASE = "186860867078fd86bd69ec6e24f7c0b15f8ed574cf58ff945724edcd23a7060d"
old = runpy.run_path(str(OLD / "assemble.py"))
once, read, sha = (old[k] for k in ("once", "read", "sha"))


def site(src):
    previous = read(OLD / "preselect.inc",
                    "ac2e6672a1a35e6fffea38d04d821601cad4e7cd31b9f38b074c12330dce4701")
    assert src.endswith(previous.decode())
    updated = once(src, previous.decode(), (HERE / "preselect.inc").read_text())
    compile(updated, "checked_site", "exec")
    return updated


def build(root, private, destination):
    assert __debug__ and sys.flags.isolated and sys.flags.dont_write_bytecode
    previous = private.parent / "pair8e" / "bundle"
    meta = json.loads(read(previous / "manifest.json", BASE))
    read(private / "binding.json", meta["inputs"])
    units = {name: read(previous / name, pin) for name, pin in meta["files"].items()}
    ctrl = once(units["control.py"], b"PAIR8-WINDOW1-READY5", b"PAIR8-WINDOW1-READY6")
    ctrl = once(ctrl, b"authority64/local13/pair8e", b"authority64/local13/pair8f")
    units["control.py"] = once(ctrl, b"local13-pair8-window5", b"local13-pair8-window6")
    src = units["window.py"].decode()
    tree = ast.parse(src)
    label, = (ast.literal_eval(node.value) for node in tree.body
              if isinstance(node, ast.Assign) and len(node.targets) == 1
              and getattr(node.targets[0], "id", None) == "UNIT")
    assert label.endswith("window5")
    new_label = label[:-1] + "6"
    src = once(src, label, new_label, 2)
    original = ast.literal_eval(tree.body[1].value)
    units["window.py"] = once(src, "SITE=" + repr(original), "SITE=" + repr(site(original))).encode()
    units["guest.py"] = once(units["guest.py"], label.encode(), new_label.encode())
    for name, data in units.items():
        compile(data, name, "exec")
    meta.update(schema="local13-pair8-window6", files={k: sha(v) for k, v in units.items()})
    units["manifest.json"] = json.dumps(meta, sort_keys=True).encode()
    destination.mkdir(mode=0o700)
    for name, data in units.items():
        with (destination / name).open("xb") as out:
            out.write(data)
    print("PAIR8 READY6", sha(units["manifest.json"]), "guest", sha(units["guest.py"]),
          "window", sha(units["window.py"]))


if __name__ == "__main__":
    build(*map(Path, sys.argv[1:]))
