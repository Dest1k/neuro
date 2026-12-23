"""Assemble the BOUNDED193 duration-only variant of the sealed STEADY192 kit."""

import argparse
import ast
from pathlib import Path
import sys

here = Path(__file__).resolve().parent
sys.path[:0] = [str(here), str(here.parent / "dual176")]
from assemble import read_kit, digest, WORKER
from check_binary import NEW as IMAGE


BASE = "ab0fcda8eabcda4049df783a6a4a65607d706134cc9629b2d7d01ef480610041"


def compose(base, output, image):
    old = read_kit(base, BASE)
    files = old.copy()

    def edit(path, before, after):
        if files[path].count(before) != 1:
            raise ValueError(f"source mismatch in {path}")
        files[path] = files[path].replace(before, after)

    def pin(path, dep):
        edit(path, digest(old[dep]).encode(), digest(files[dep]).encode())

    if digest(files["./package/live19_miner"]) != WORKER:
        raise ValueError("unexpected worker")
    binary = "./package/live19_miner"
    files[binary] = image.read_bytes()
    if digest(files[binary]) != IMAGE or len(files[binary]) != len(old[binary]):
        raise ValueError("unexpected replacement image")
    parent, inner = "./package/parent25.py", "./package/SHA256SUMS"
    worker, replay, delivery = "./worker25.py", "./replay26.py", "./delivery83.py"
    build, session = "./build81.py", "./session81.py"
    for dep in (parent, worker, replay, delivery):
        pin(dep, binary)
    for dep in (binary, parent):
        pin(inner, dep)
    for dep in (worker, replay, session):
        pin(dep, inner)
    pin(build, worker)
    for dep in (worker, replay, delivery, build):
        pin(session, dep)
    edit(session, repr(str(base)).encode(), repr(str(output)).encode())
    for name, data in files.items():
        if name.endswith(".py"):
            ast.parse(data, filename=name)
    return files


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("image", type=Path)
    args = parser.parse_args()
    base, out = args.base.resolve(), args.output.resolve()
    if base.parent != out.parent or out.exists():
        raise ValueError("expected an unused sibling directory")
    files = compose(base, out, args.image)
    out.mkdir(mode=0o700)
    (out / "package").mkdir(mode=0o700)
    for name, data in files.items():
        path = out / name
        path.write_bytes(data)
        path.chmod(0o500 if name == "./package/live19_miner" else 0o400)
    manifest = "".join(f"{digest(files[k])}  {k}\n" for k in sorted(files)).encode()
    (out / "SHA256SUMS").write_bytes(manifest)
    print(digest(manifest), digest(files["./package/SHA256SUMS"]))


if __name__ == "__main__":
    main()
