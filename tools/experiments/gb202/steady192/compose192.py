"""Assemble a separate four-GPU steady interval using the sealed WIDE178 kit."""

import argparse
import ast
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "dual176"))
from assemble import read_kit, digest, WORKER


BASE = "d5c1e4a7aadf0036095795e01be3fdbf8915e5ce964cb21ec17e6c41088f53c2"


def compose(base, output):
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
    parent, inner = "./package/parent25.py", "./package/SHA256SUMS"
    worker, replay, build = "./worker25.py", "./replay26.py", "./build81.py"
    session = "./session81.py"

    # Preserve the 4 and 6 second gaps. The global commit deadline still
    # applies on every protected tick, including the first active phase.
    edit(parent, b"NEURO_MAX_SECONDS='40'", b"NEURO_MAX_SECONDS='94'")
    edit(parent, b"end = time.monotonic() + 46", b"end = time.monotonic() + 100")
    pin(inner, parent)
    for name in (worker, replay, session):
        pin(name, inner)

    edit(worker, b"self.until = clock() + 36 * NS", b"self.until = clock() + 90 * NS")
    # Keep wactive tied to the initial proof. Extend only the already
    # active phase under the original protected 45 ms loop. Leave enough
    # time for two post-window progress samples at the 200 ms gap limit.
    start_thread = b"        self.thread = threading.Thread(target=self._heartbeat,"
    edit(worker, start_thread,
         b"        self._live(70_450 * MS)\n        self._ready()\n" + start_thread)
    pin(build, worker)

    # Keep all recovery deadlines, lease and client hard stop. Enter the
    # worker before t=10 and leave over five seconds for startup plus
    # dispatch outside the steady phase. Abort on actual budget exhaustion.
    hook = b"        job=swap(job,\"gpu_uuid=expected['uuid']\""
    edit(build, hook, b"""        job=swap(job,'spend=74,exchange=76,client=96','spend=86,exchange=88,client=96')
        job=swap(job,"left58(EARLY58['commit'])>38*NS and left58(EARLY58['spend'])>11*NS",
                 "left58(EARLY58['commit'])>90*NS")
""" + hook)
    for dep in (worker, replay, build):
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
