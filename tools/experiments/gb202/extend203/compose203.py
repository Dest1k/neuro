"""Build the B-only resume variant from the sealed SLICE200 kit."""
import argparse
import ast
from pathlib import Path
import sys

here = Path(__file__).resolve().parent
sys.path.insert(0, str(here.parent / "dual176"))
from assemble import read_kit, digest

BASE = "6ebfff3c1debf4ff19e3c103db895de8b56f230765665878ad02fd1689ed7594"


def compose(base, output):
    old = read_kit(base, BASE)
    files = old.copy()

    def edit(path, before, after):
        if files[path].count(before) != 1:
            raise ValueError(f"source mismatch in {path}")
        files[path] = files[path].replace(before, after)

    def pin(path, dep):
        edit(path, digest(old[dep]).encode(), digest(files[dep]).encode())

    resident, inner = "./package/bench_resident_loopback.py", "./package/SHA256SUMS"
    worker, replay = "./worker25.py", "./replay26.py"
    build, session = "./build81.py", "./session81.py"
    edit(resident, b"def _audit(root, report, *, through_ns=None):",
         b"def _audit(root, report, *, through_ns=None, capture=None):")
    point = b'        if "pipe_shutdown_ns" in report:\n            # Keep both'
    edit(resident, point, b'''        if capture is not None:
            capture[key] = (output, rows[-1][0], [row for row in samples if row[0] >= end])
''' + point)
    pin(inner, resident)
    for dep in (worker, replay, session):
        pin(dep, inner)
    helper = (here / "extend.py").read_bytes()
    edit(worker, b"class Worker:", helper + b"\n\nclass Worker:")
    edit(worker, b"""        self._audit()
        phase = self.phases[-1]
        phase['request_end_ns'] = clock()""",
         b"""        phase = self.phases[-1]
        phase['last_ns'] = clock()
        captured = {}
        self.lib.bench_resident_loopback._audit(self.root, self.report, capture=captured)
        phase['request_end_ns'] = clock()
        self.checkpoint = (frozen(self.report), captured)""")
    point = b"                self.lib.bench_resident_loopback._audit(self.root, self.report, through_ns=begin)"
    edit(worker, point, b"""                if self.state == 'resume':
                    checkpoint, self.checkpoint = self.checkpoint, None
                    extend(self.root, self.report, begin, checkpoint, self.lib.bench_resident_loopback)
                else:
    """ + point)
    # The gate deliberately catches publication errors. Preserve the first
    # location before it does, without touching the actual failure protocol.
    point = b"    def _publish(self, decision, epoch, sample):\n"
    edit(worker, point, point + b"""        try:
            self._send_frame(decision, epoch, sample)
        except Exception as exc:
            stamp = clock()
            tb = exc.__traceback__.tb_next
            self.report.setdefault('publish_error', dict(
                at_ns=stamp, error=type(exc).__name__, phase=self.state,
                line=tb.tb_lineno if tb else None))
            raise

    def _send_frame(self, decision, epoch, sample):
""")
    pin(build, worker)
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
