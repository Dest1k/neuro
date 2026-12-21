"""Preserve READY6 authority and timing. Record why the first intake check fails."""
import ast
import json
from pathlib import Path
import runpy
import sys

HERE = Path(__file__).resolve().parent
BASE = "a88f6ebc9c6f4a2d705968ef559b2a62016228a7b6ad38fa153dacafcfe3b94b"
old = runpy.run_path(str(HERE.parent / "pair8_select" / "assemble.py"))
once, read, sha = (old[k] for k in ("once", "read", "sha"))


def site(src):
    # The diagnostic fields are taken from the same observation as the veto.
    src = once(src, """def stock(final=True):
 s=ac.status()
 status_ok(s)
""", """def stock(final=True, audit=None):
 s=ac.status()
 status_ok(s)
 if audit is not None:
  audit.update(benchmark_hold=bool(s['benchmark_hold']),gpu_unknown=bool(s['gpu_unknown']),
               unknown_count=len(s['unknown']),miner_resume_hold=bool(s['miner_resume_hold']),
               miner_running=bool(s['miner_running']),running=s['srb_state']=='running',
               resumed=None,probe_rc=None)
""")
    src = once(src, """ return resumed()>1 and sp.run(['pgrep','-x','neuro_miner'],stdout=sp.DEVNULL,timeout=2).returncode==1""",
               """ ok=resumed()>1
 if audit is not None:audit['resumed']=ok
 if not ok:return False
 rc=sp.run(['pgrep','-x','neuro_miner'],stdout=sp.DEVNULL,timeout=2).returncode
 if audit is not None:audit['probe_rc']=rc
 return rc==1""")
    src = once(src, """ assert not os.path.lexists(d/'REVOKE') and stock(False)""",
               """ check=dict(revoked=os.path.lexists(d/'REVOKE'))
 if check['revoked'] or not stock(False,check):
  failure=AssertionError('intake denied')
  failure.intake_check=check
  raise failure""")
    compile(src, "checked_site", "exec")
    return src


def window(src):
    tree = ast.parse(src)
    label, = (ast.literal_eval(node.value) for node in tree.body
              if isinstance(node, ast.Assign) and len(node.targets) == 1
              and getattr(node.targets[0], "id", None) == "UNIT")
    assert label.endswith("window6")
    new_label = label[:-1] + "7"
    src = once(src, label, new_label, 2)
    original = ast.literal_eval(tree.body[1].value)
    src = once(src, "SITE=" + repr(original), "SITE=" + repr(site(original)))
    marker = '        if hasattr(exc,"selection_history"):'
    src = once(src, marker, '''        if hasattr(exc,"intake_check"):
            failure["intake"] = exc.intake_check
''' + marker)
    return src, label, new_label


def build(root, private, destination):
    assert __debug__ and sys.flags.isolated and sys.flags.dont_write_bytecode
    previous = private.parent / "pair8f" / "bundle"
    meta = json.loads(read(previous / "manifest.json", BASE))
    read(private / "binding.json", meta["inputs"])
    units = {name: read(previous / name, pin) for name, pin in meta["files"].items()}
    ctrl = once(units["control.py"], b"PAIR8-WINDOW1-READY6", b"PAIR8-WINDOW1-READY7")
    ctrl = once(ctrl, b"authority64/local13/pair8f", b"authority64/local13/pair8g")
    units["control.py"] = once(ctrl, b"local13-pair8-window6", b"local13-pair8-window7")
    src, label, new_label = window(units["window.py"].decode())
    units["window.py"] = src.encode()
    units["guest.py"] = once(units["guest.py"], label.encode(), new_label.encode())
    for name, data in units.items():
        compile(data, name, "exec")
    meta.update(schema="local13-pair8-window7", files={k: sha(v) for k, v in units.items()})
    units["manifest.json"] = json.dumps(meta, sort_keys=True).encode()
    destination.mkdir(mode=0o700)
    for name, data in units.items():
        with (destination / name).open("xb") as out:
            out.write(data)
    print("PAIR8 READY7", sha(units["manifest.json"]), "guest", sha(units["guest.py"]),
          "window", sha(units["window.py"]))


if __name__ == "__main__":
    build(*map(Path, sys.argv[1:]))
