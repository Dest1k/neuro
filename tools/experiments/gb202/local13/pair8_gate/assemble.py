"""Build the separate READY9 namespace for review, distinguishing the first pre-commit veto."""
import ast
import json
from pathlib import Path
import runpy
import sys

HERE = Path(__file__).resolve().parent
BASE = "4621a1231afdaf288b8304d7f0f8f0c29ad4db55409c5d9cd477ca9be49e27f4"
helpers = runpy.run_path(str(HERE.parent / "pair8_select" / "assemble.py"))
once, read, sha = (helpers[k] for k in ("once", "read", "sha"))


def site(source):
    # Split the existing short-circuit expression, preserving the order of
    # reads. The supervisor already records the first failed source line.
    old = "  assert prior==live and watcher.count()==count and not watcher.watch(0)"
    checks = ("prior==live", "watcher.count()==count", "not watcher.watch(0)")
    new = "\n".join("  assert " + expr for expr in checks)
    updated = once(source, old, new)
    assert once(updated, new, old) == source
    compile(updated, "checked_site", "exec")
    return updated


def build(root, private, destination):
    assert __debug__ and sys.flags.isolated and sys.flags.dont_write_bytecode
    previous = private.parent / "pair8h" / "bundle"
    meta = json.loads(read(previous / "manifest.json", BASE))
    assert meta["schema"] == "local13-pair8-window8"
    read(private / "binding.json", meta["inputs"])
    units = {name: read(previous / name, pin) for name, pin in meta["files"].items()}
    ctrl = once(units["control.py"], b"PAIR8-WINDOW1-READY8", b"PAIR8-WINDOW1-READY9")
    ctrl = once(ctrl, b"authority64/local13/pair8h", b"authority64/local13/pair8i")
    units["control.py"] = once(ctrl, b"local13-pair8-window8", b"local13-pair8-window9")
    tree = ast.parse(units["window.py"])
    label, = (ast.literal_eval(node.value) for node in tree.body
              if isinstance(node, ast.Assign) and len(node.targets) == 1
              and getattr(node.targets[0], "id", None) == "UNIT")
    assert label.endswith("window8")
    for name, count in (("window.py", 2), ("guest.py", 1)):
        units[name] = once(units[name], label.encode(), (label[:-1] + "9").encode(), count)
    previous_site = ast.literal_eval(tree.body[1].value)
    units["window.py"] = once(units["window.py"], ("SITE=" + repr(previous_site)).encode(),
                              ("SITE=" + repr(site(previous_site))).encode())
    for name, data in units.items():
        compile(data, name, "exec")
    meta.update(schema="local13-pair8-window9", files={k: sha(v) for k, v in units.items()})
    units["manifest.json"] = json.dumps(meta, sort_keys=True).encode()
    destination.mkdir(mode=0o700)
    for name, data in units.items():
        with (destination / name).open("xb") as out:
            out.write(data)
    print("PAIR8 READY9", sha(units["manifest.json"]), "guest", sha(units["guest.py"]),
          "window", sha(units["window.py"]))


if __name__ == "__main__":
    build(*map(Path, sys.argv[1:]))
