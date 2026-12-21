"""Preserve the accepted transport. Overlap only the two independent table reads."""
import ast
import json
from hashlib import sha256
from pathlib import Path
import sys

BASE = "0909eeb1e53ad9ea0aa0a1a677d78776e08000c8e4f9cc9a2cf7cc6bd1fa2b9d"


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
    # The unchanged caller times the entire sample including thread teardown.
    src = once(src,'''    host_table = (proc / "net/tcp").read_text()
    model_table = (proc / str(model_pid) / "net/tcp").read_text()''',
               '''    with ThreadPoolExecutor(max_workers=1) as pool:
        host_read = pool.submit((proc / "net/tcp").read_text)
        model_table = (proc / str(model_pid) / "net/tcp").read_text()
        host_table = host_read.result()''')
    src = once(src," assert paired_window48(sample48,time.monotonic_ns)[0]",
               """ ok,series=paired_window48(sample48,time.monotonic_ns)
 if not ok:
  failure=AssertionError('internal observations')
  failure.pair_history=series
  raise failure""")
    src = "from concurrent.futures import ThreadPoolExecutor\n"+src
    compile(src,"checked_site","exec")
    return src


def window(src):
    src = once(src,"runtime-window2","runtime-window3",2)
    old = ast.literal_eval(ast.parse(src).body[1].value)
    src = once(src, "SITE="+repr(old),"SITE="+repr(site(old)))
    return once(src,'''        record("unconfirmed" if action=="post" else "fault",dict(at=now(),reason=type(exc).__name__))''',
                '''        failure = dict(at=now(),reason=type(exc).__name__,places=[])
        tb = exc.__traceback__
        while tb:
            code = tb.tb_frame.f_code
            if code.co_filename in ("checked_site", __file__):
                failure["places"].append([code.co_name,tb.tb_lineno])
            tb = tb.tb_next
        if hasattr(exc,"pair_history"):
            failure["series"] = exc.pair_history
        record("unconfirmed" if action=="post" else "fault",failure)''')


def build(root, private, destination):
    assert __debug__ and sys.flags.isolated and sys.flags.dont_write_bytecode
    previous = private.parent/"pair8b"/"bundle"
    meta = json.loads(read(previous/"manifest.json",BASE))
    read(private/"binding.json",meta["inputs"])
    units = {name:read(previous/name,pin) for name,pin in meta["files"].items()}
    ctrl = once(units["control.py"],b"PAIR8-WINDOW1-READY2",b"PAIR8-WINDOW1-READY3")
    ctrl = once(ctrl,b"authority64/local13/pair8b",b"authority64/local13/pair8c")
    units["control.py"] = once(ctrl,b"local13-pair8-window2",b"local13-pair8-window3")
    units["window.py"] = window(units["window.py"].decode()).encode()
    units["guest.py"] = once(units["guest.py"],b"runtime-window2",b"runtime-window3")
    for name,data in units.items():
        compile(data,name,"exec")
    meta.update(schema="local13-pair8-window3",files={k:sha(v) for k,v in units.items()})
    units["manifest.json"] = json.dumps(meta,sort_keys=True).encode()
    destination.mkdir(mode=0o700)
    for name,data in units.items():
        with (destination/name).open("xb") as out:
            out.write(data)
    print("PAIR8 READY3",sha(units["manifest.json"]),"guest",sha(units["guest.py"]),
          "window",sha(units["window.py"]))


if __name__ == "__main__":
    build(*map(Path,sys.argv[1:]))
