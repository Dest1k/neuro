"""Rebind SETTLE117 or WIDE118 to the same SAMPLE169 worker offline."""

import argparse
import ast
import hashlib
from pathlib import Path


DUAL = "328049f74824b3db7a6c4579ad70419530fcf9816be111b901034d65e5281573"
FOUR = "1fa545cc04b9f1667b0c5e94be010d52597b614e8e6ca588bd97d94c5aca5787"
SAMPLE = "a236a1a78f7424d57378de509c30503759d9e7fbed4eb0ef24329430bbae8871"
WORKER = "eb4898f28bcd597961bb4cd510e5e642a4c6713fab8a2382bd823c52f8095dc3"


def digest(data):
    return hashlib.sha256(data).hexdigest()


def read_kit(root, expected):
    manifest = (root / "SHA256SUMS").read_bytes()
    if digest(manifest) != expected:
        raise ValueError("unexpected source kit")
    files = {}
    for line in manifest.decode("ascii").splitlines():
        pin, name = line.split()
        path = root / name
        if not name.startswith("./") or path.resolve() != path or not path.is_relative_to(root):
            raise ValueError("unbound source")
        data = path.read_bytes()
        if digest(data) != pin or name in files:
            raise ValueError(name)
        files[name] = data
    return files


def current_section(data):
    start = data.index(b"def current():")
    return data[start:data.index(b"def _pair_read(", start)]


def compose(dual, sample, output, *, four=False):
    old = read_kit(dual, FOUR if four else DUAL)
    recent = read_kit(sample, SAMPLE)
    files = old.copy()

    def update(name, before, after):
        if files[name].count(before) != 1:
            raise ValueError(f"unmatched source in {name}")
        files[name] = files[name].replace(before, after)

    def pin(name, dep):
        update(name, digest(old[dep]).encode(), digest(files[dep]).encode())

    image = "./package/live19_miner"
    files[image] = recent[image]
    if digest(files[image]) != WORKER:
        raise ValueError("unexpected worker")
    for name in ("./worker25.py", "./delivery83.py", "./package/parent25.py", "./replay26.py"):
        pin(name, image)
    for name in (image, "./package/parent25.py"):
        pin("./package/SHA256SUMS", name)
    for name in ("./worker25.py", "./replay26.py", "./session81.py"):
        pin(name, "./package/SHA256SUMS")
    update("./replay26.py", str(len(old[image])).encode(), str(len(files[image])).encode())

    # Preserve the original monitor and record rejected thermal samples at source.
    files["./sample.py"] = recent["./sample.py"]
    instrument = b"""    pinned(V/'sample.py','%s')
    instrument=runpy.run_path(str(V/'sample.py'))['instrument']
    board,fault=instrument(board,files['release/first_fault.py'].decode())
    files['release/first_fault.py']=fault.encode()
""" % digest(files["./sample.py"]).encode()
    anchor = b"    files['release/board.py']=runpy.run_path(str(V/'dual_board.py'))"
    update("./build81.py", anchor, instrument + anchor)
    pin("./build81.py", "./worker25.py")

    session = "./session81.py"
    # Use the current mandate and spent-operation logic for both configurations.
    update(session, current_section(old[session]), current_section(recent[session]))
    for dep in ("./worker25.py", "./replay26.py", "./delivery83.py", "./build81.py"):
        pin(session, dep)
    update(session, repr(str(dual)).encode(), repr(str(output)).encode())
    for name, data in files.items():
        if name.endswith(".py"):
            ast.parse(data, filename=name)
    return files


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--four", action="store_true", help="use WIDE118 instead of SETTLE117")
    parser.add_argument("base", type=Path)
    parser.add_argument("sample", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    out = args.output.resolve()
    files = compose(args.base.resolve(), args.sample.resolve(), out, four=args.four)
    out.mkdir(mode=0o700)
    (out / "package").mkdir(mode=0o700)
    for name, data in files.items():
        (out / name).write_bytes(data)
        (out / name).chmod(0o500 if name == "./package/live19_miner" else 0o400)
    manifest = "".join(f"{digest(files[k])}  {k}\n" for k in sorted(files)).encode()
    (out / "SHA256SUMS").write_bytes(manifest)
    print(digest(manifest), digest(files["./package/SHA256SUMS"]))


if __name__ == "__main__":
    main()
