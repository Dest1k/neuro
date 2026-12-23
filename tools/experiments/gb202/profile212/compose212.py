"""Rebind a sealed EXTEND203 kit to a separately pinned PROFILE212 image."""

import argparse
import ast
from pathlib import Path
import sys

here = Path(__file__).resolve().parent
sys.path.insert(0, str(here.parent / "dual176"))
from assemble import digest, read_kit


BASE = "464ba9852cd9ced8a90f894b69bae6c607d6cef3ba9e09c8893ad491bf1e5639"
BINARY = "./package/live19_miner"
INNER = "./package/SHA256SUMS"


def compose(base, output, image, expected_sha256, *, base_sha=BASE):
    old = read_kit(base, base_sha)
    files = old.copy()

    def edit(path, before, after):
        if files[path].count(before) != 1:
            raise ValueError(f"source mismatch in {path}")
        files[path] = files[path].replace(before, after)

    def pin(path, dep):
        edit(path, digest(old[dep]).encode(), digest(files[dep]).encode())

    # Match the delivery and replay size limit. Read and pin the same bytes.
    with image.open("rb") as stream:
        data = stream.read((16 << 20) + 1)
    if (len(data) > 16 << 20 or not data.startswith(b"\x7fELF")
            or digest(data) != expected_sha256 or data == old[BINARY]):
        raise ValueError("unexpected replacement image")
    files[BINARY] = data

    parent, worker = "./package/parent25.py", "./worker25.py"
    replay, delivery = "./replay26.py", "./delivery83.py"
    build, session = "./build81.py", "./session81.py"
    for path in (parent, worker, replay, delivery):
        pin(path, BINARY)
    edit(replay, f".st_size == {len(old[BINARY])},".encode(),
         f".st_size == {len(data)},".encode())
    for dep in (BINARY, parent):
        pin(INNER, dep)
    for path in (worker, replay, session):
        pin(path, INNER)
    pin(build, worker)
    for dep in (worker, replay, delivery, build):
        pin(session, dep)
    # A byte-identical offline copy still names the original sealed directory.
    binding, = (line for line in old[session].splitlines() if line.startswith(b"v81=P("))
    edit(session, binding, f"v81=P({str(output)!r})".encode())
    for name, source in files.items():
        if name.endswith(".py"):
            ast.parse(source, filename=name)
    return files


def main(*, base_sha=BASE):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("image", type=Path)
    parser.add_argument("expected_sha256")
    args = parser.parse_args()
    base, out = args.base.resolve(), args.output.resolve()
    if base.parent != out.parent or out.exists() or args.output.is_symlink():
        raise ValueError("expected an unused sibling directory")
    files = compose(base, out, args.image, args.expected_sha256, base_sha=base_sha)
    out.mkdir(mode=0o700)
    (out / "package").mkdir(mode=0o700)
    for name, data in files.items():
        path = out / name
        path.write_bytes(data)
        path.chmod(0o500 if name == BINARY else 0o400)
    manifest = "".join(f"{digest(files[k])}  {k}\n" for k in sorted(files)).encode()
    (out / "SHA256SUMS").write_bytes(manifest)
    print(digest(manifest), digest(files[INNER]))


if __name__ == "__main__":
    main()
