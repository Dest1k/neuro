"""Assemble an isolated B controller with a scoped Python switch interval."""

import argparse
import ast
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "dual176"))
from assemble import read_kit, digest


BASE = "7bd95195c7d4de6dd493b62487b8debfb8eeedc0ec9612316ef806822aafbde2"


# This scope belongs to the standalone apply process, never the model.
SCOPE = """@contextlib.contextmanager
def controller_interval():
    prior = sys.getswitchinterval()
    try:
        sys.setswitchinterval(0.001)
        yield
    finally:
        sys.setswitchinterval(prior)

"""
APPLY = "with mutex(),ac.lock():trial()"
SCOPED = "with mutex(),ac.lock(),controller_interval():trial()"


def compose(base, output):
    old = read_kit(base, BASE)
    files = old.copy()

    def edit(path, before, after):
        if files[path].count(before) != 1:
            raise ValueError(f"source mismatch in {path}")
        files[path] = files[path].replace(before, after)

    def pin(path, dep):
        edit(path, digest(old[dep]).encode(), digest(files[dep]).encode())

    build, session = "./build81.py", "./session81.py"
    hook = b"        job=swap(job,'spend=74,exchange=76,client=96'"
    marker = "def perform(action):"
    change = (f"        job=swap(job,{marker!r},{(SCOPE + marker)!r})\n"
              f"        job=swap(job,{APPLY!r},{SCOPED!r})\n")
    edit(build, hook, change.encode() + hook)
    pin(session, build)
    edit(session, repr(str(base)).encode(), repr(str(output)).encode())
    for name, data in files.items():
        if name.endswith(".py"):
            ast.parse(data, filename=name)
    return files


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    base, out = args.base.resolve(), args.output.resolve()
    if base.parent != out.parent or out.exists():
        raise ValueError("expected an unused sibling directory")
    files = compose(base, out)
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
