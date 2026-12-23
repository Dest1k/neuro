# SPDX-License-Identifier: MIT
"""Charge time since a validated gateway sample against the next poll delay."""
import argparse
import ast
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "dual176"))
from assemble import read_kit, digest

BASES = {
    16: "ea4a99882618591d6c748e41b32f4157476f3bace83bfef29a397601ba494b9f",
    32: "c0c9a8b30092ebee550f7f2e9c28e5fbfd22be7b959edee3916cbe772e1880ed",
}

# The validated 'at' and bt() share CLOCK_BOOTTIME. Take the stamp under
# the step lock. No catch-up series, extra poller or time credit on a fault.
CHANGES = (
    ("            while not done.wait(.009):",
     """            delay = .009
            while not done.wait(delay):"""),
    ("""                        delivery_ready.notify_all()
                protect()""",
     """                        delivery_ready.notify_all()
                    due = None if phase == 'draining' else ch._last['at'] + 9_000_000
                protect()
                delay = .009 if due is None else max(0, due - bt()) / 1_000_000_000"""),
)


def compose(base, output, width):
    files = read_kit(base, BASES[width])
    build, session = "./build81.py", "./session81.py"

    def edit(key, old, new):
        if files[key].count(old) != 1:
            raise ValueError(f"source mismatch in {key}")
        files[key] = files[key].replace(old, new)

    # Both legs use the same policy and the builder calculates CHECKS26
    # over the transformed client and watcher. Keep the two worker images.
    hook = b"    job=render(raw.decode().replace(OLD,NEW))\n"
    changes = "".join(f"    job=swap(job,{old!r},{new!r})\n" for old, new in CHANGES)
    before = digest(files[build])
    edit(build, hook, hook + changes.encode())
    edit(session, before.encode(), digest(files[build]).encode())
    line, = [row for row in files[session].splitlines() if row.startswith(b"v81=P(")]
    edit(session, line, f"v81=P({str(output)!r})".encode())
    for name in (build, session):
        ast.parse(files[name], filename=name)
    return files


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("width", type=int, choices=BASES)
    parser.add_argument("base", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    base, out = args.base.resolve(), args.output.resolve()
    if base.parent != out.parent or out.exists() or args.output.is_symlink():
        raise ValueError("expected an unused sibling directory")
    files = compose(base, out, args.width)
    out.mkdir(mode=0o700)
    (out / "package").mkdir(mode=0o700)
    for name, data in files.items():
        path = out / name
        path.write_bytes(data)
        path.chmod(0o500 if name == "./package/live19_miner" else 0o400)
    manifest = "".join(f"{digest(files[k])}  {k}\n" for k in sorted(files)).encode()
    (out / "SHA256SUMS").write_bytes(manifest)
    print(args.width, digest(manifest), digest(files["./package/SHA256SUMS"]))


if __name__ == "__main__":
    main()
