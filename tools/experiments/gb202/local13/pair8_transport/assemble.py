"""One reviewed transport change from the sealed WINDOW1 files."""
from pathlib import Path
from hashlib import sha256
import json
import sys

HERE = Path(__file__).resolve().parent
OLD = "78eca9862eb33d674d2aa773dbe2e61c1e45e32e5096cb067ceed0e4d090af50"


def sha(b):
    return sha256(b).hexdigest()


def read(path, pin):
    assert path.resolve(strict=True) == path and path.is_file()
    data = path.read_bytes()
    assert sha(data) == pin
    return data


def build(root, private, destination):
    assert __debug__ and sys.flags.isolated and sys.flags.dont_write_bytecode
    original = private.parent/"pair8"/"bundle"
    meta = json.loads(read(original/"manifest.json",OLD))
    read(private/"binding.json",meta["inputs"])
    units = {name:read(original/name,pin) for name,pin in meta["files"].items()}
    def change(name, old, new, n=1):
        assert units[name].count(old) == n
        units[name] = units[name].replace(old,new)
    change("control.py",b"PAIR8-WINDOW1-READY1",b"PAIR8-WINDOW1-READY2")
    change("control.py",b"authority64/local13/pair8",b"authority64/local13/pair8b")
    change("control.py",b"local13-pair8-window1",b"local13-pair8-window2")
    change("window.py",b"example/runtime",b"example/runtime2",2)
    change("guest.py",b"example/runtime",b"example/runtime2")
    prefix, sep, _ = units["wire.py"].partition(b"def exchange(")
    assert sep
    units["wire.py"] = prefix+(HERE/"exchange.inc").read_bytes()
    for name,data in units.items():
        compile(data,name,"exec")
    meta.update(schema="local13-pair8-window2",files={k:sha(v) for k,v in units.items()})
    units["manifest.json"] = json.dumps(meta,sort_keys=True).encode()
    destination.mkdir(mode=0o700)
    for name,data in units.items():
        with (destination/name).open("xb") as out:
            out.write(data)
    print("PAIR8 READY2",sha(units["manifest.json"]),"guest",sha(units["guest.py"]),
          "window",sha(units["window.py"]))


if __name__ == "__main__":
    build(*map(Path,sys.argv[1:]))
