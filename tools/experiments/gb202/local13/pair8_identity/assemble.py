"""Build the separate READY10 namespace for review, classifying a counter veto on the strict second snapshot."""
import ast
import json
from pathlib import Path
import runpy
import sys

HERE = Path(__file__).resolve().parent
BASE = "9e042ec779c491d2586a5a0167d30175ff8a9a175702460dff0628136c6928eb"
helpers = runpy.run_path(str(HERE.parent / "pair8_select" / "assemble.py"))
once, read, sha = (helpers[k] for k in ("once", "read", "sha"))


def site(source):
    # Reference is only for attribution. Passing it as "prior" would change
    # the parser to drain mode, which permits some closing states.
    updated = once(source, "def front(raw, address, pid):",
                   "def front(raw, address, pid, reference=None):")
    updated = once(updated, "return _snapshot(raw,address,pid,None)",
                   "return _snapshot(raw,address,pid,None,reference=reference)")
    updated = once(updated, "def _snapshot(raw, address, pid, prior, pending=None):",
                   "def _snapshot(raw, address, pid, prior, pending=None, reference=None):")
    updated = once(updated, "def connections():", "def connections(reference=None):")
    updated = once(updated, "':30000'),address,PROXY)\ndef rules(",
                   "':30000'),address,PROXY,reference)\ndef rules(")
    updated = once(updated, "  live=connections()\n", "  live=connections(prior)\n")
    check = '''        sent, received, acked = (_number(_field(fields,k)) for k in
                                 ("bytes_sent","bytes_received","bytes_acked"))'''
    block = '''        try:
            sent, received, acked = (_number(_field(fields,k)) for k in
                                     ("bytes_sent","bytes_received","bytes_acked"))
        except ValueError as exc:
            if reference is not None and hasattr(exc, "counter"):
                if peer not in reference:
                    exc.response_peer = "absent"
                elif reference[peer] == (inode, cookie):
                    exc.response_peer = "same"
                else:
                    exc.response_peer = "different"
            raise'''
    updated = once(updated, check, block)
    compile(updated, "checked_site", "exec")
    return updated


def recorder(source):
    anchor = '            failure["counter"] = exc.counter'
    return once(source, anchor, anchor + '''
            if hasattr(exc, "response_peer"):
                failure["response_peer"] = exc.response_peer''')


def build(root, private, destination):
    assert __debug__ and sys.flags.isolated and sys.flags.dont_write_bytecode
    previous = private.parent / "pair8i" / "bundle"
    meta = json.loads(read(previous / "manifest.json", BASE))
    assert meta["schema"] == "local13-pair8-window9"
    read(private / "binding.json", meta["inputs"])
    units = {name: read(previous / name, pin) for name, pin in meta["files"].items()}
    ctrl = once(units["control.py"], b"PAIR8-WINDOW1-READY9", b"PAIR8-WINDOW1-READY10")
    ctrl = once(ctrl, b"authority64/local13/pair8i", b"authority64/local13/pair8j")
    units["control.py"] = once(ctrl, b"local13-pair8-window9", b"local13-pair8-window10")
    tree = ast.parse(units["window.py"])
    label, = (ast.literal_eval(node.value) for node in tree.body
              if isinstance(node, ast.Assign) and len(node.targets) == 1
              and getattr(node.targets[0], "id", None) == "UNIT")
    assert label.endswith("window9")
    for name, count in (("window.py", 2), ("guest.py", 1)):
        units[name] = once(units[name], label.encode(), (label[:-1] + "10").encode(), count)
    previous_site = ast.literal_eval(tree.body[1].value)
    units["window.py"] = once(units["window.py"], ("SITE=" + repr(previous_site)).encode(),
                              ("SITE=" + repr(site(previous_site))).encode())
    units["window.py"] = recorder(units["window.py"].decode()).encode()
    for name, data in units.items():
        compile(data, name, "exec")
    meta.update(schema="local13-pair8-window10", files={k: sha(v) for k, v in units.items()})
    units["manifest.json"] = json.dumps(meta, sort_keys=True).encode()
    destination.mkdir(mode=0o700)
    for name, data in units.items():
        with (destination / name).open("xb") as out:
            out.write(data)
    print("PAIR8 READY10", sha(units["manifest.json"]), "guest", sha(units["guest.py"]),
          "window", sha(units["window.py"]))


if __name__ == "__main__":
    build(*map(Path, sys.argv[1:]))
