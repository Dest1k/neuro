# SPDX-License-Identifier: MIT
"""Make a flat operator payload from the original BURST137 staging tree."""
from hashlib import sha256
from pathlib import Path
import sys


def read(root, name, pin):
    path = root / name
    data = path.read_bytes()
    if path.resolve(strict=True) != path or sha256(data).hexdigest() != pin:
        raise ValueError(f"source mismatch for {name}")
    return data


def package(source, destination):
    root = source.resolve(strict=True)
    image = read(root, "burst137/burst137", "354863491ada8aa8ef0f1cc28223d50bde9d7e65a0017eb1385dbb380a26934d")
    parent = read(root, "burst137/parent.py", "3341c51d570095545de97afcd7742b9223e0867d00292ea7c8ca3585af03266f")
    helper = read(root, "buffer17/verify.py", "f343e7234dbe9d8d369458e7e72f8e68f03eab9ada1e103c12d75aadf7c3b3c0")
    checks = read(root, "burst137/verify.py", "4df612f3c254d130d39fa17991b5cc039cea9e7ba3cc07356da593f52f86d5b9")
    # The guest loads already checked bytes in a fresh namespace without
    # __file__. Keep the shared helpers but only the BURST137 check and CLI.
    shared = helper[:helper.index(b"def check(")]
    report = checks[checks.index(b"HASHES = "):]
    verifier = shared + b"base = globals().copy()\n" + report
    compile(verifier, "verify.py", "exec")
    compile(parent, "parent.py", "exec")
    payload = {"burst137": image, "parent.py": parent, "verify.py": verifier}
    destination.mkdir(mode=0o700)
    kit = destination / "kit"
    kit.mkdir(mode=0o700)
    hashes = []
    for name, data in payload.items():
        path = kit / name
        with path.open("xb") as out:
            out.write(data)
        path.chmod(0o400)
        hashes.append(f"{sha256(data).hexdigest()}  kit/{name}\n")
    with (destination / "SHA256SUMS").open("x", encoding="ascii") as out:
        out.writelines(hashes)


if __name__ == "__main__":
    package(*map(Path, sys.argv[1:]))
