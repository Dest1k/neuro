# SPDX-License-Identifier: MIT
"""Make a flat operator payload from the pinned CUT138 source and build trees."""
from hashlib import sha256
from pathlib import Path
import sys


def read(root, name, pin):
    path = root / name
    data = path.read_bytes()
    if path.resolve(strict=True) != path or sha256(data).hexdigest() != pin:
        raise ValueError(f"source mismatch for {name}")
    return data


def package(source, binary, destination, *, cancel141=False):
    root = source.resolve(strict=True)
    if binary.name != "cut138" or binary.is_symlink():
        raise ValueError("unexpected CUT138 executable")
    pin = ("4001d60b28c07b6c21ba9751408dac0c0f261b8f687f3bfeea6ed14ba6f9645a" if cancel141 else
           "982a1e047fd34230ad9557bb5885d1cd3b71a9407875128176c0b61047a1a20f")
    image = read(binary.resolve(strict=True).parent, "cut138", pin)
    parent = read(root, "burst137/parent.py", "a8bf078bf35a021512dbdc4cdecafd7cdfa58f6fad712a88003dd04fedc7dfb4")
    helper = read(root, "buffer17/verify.py", "f343e7234dbe9d8d369458e7e72f8e68f03eab9ada1e103c12d75aadf7c3b3c0")
    checks = read(root, "cut138/verify.py", "b1f2b5e80fc2b24564705a5e90de3fd44acb76a27fe3880c68976ce3c67d65e5")
    # The guest loads already checked bytes in a fresh namespace without
    # __file__. Keep the shared helpers but only the CUT138 check and CLI.
    shared = helper[:helper.index(b"def check(")]
    report = checks[checks.index(b"ARM_FIELDS = "):]
    verifier = shared + b"base = globals().copy()\n" + report
    compile(verifier, "verify.py", "exec")
    compile(parent, "parent.py", "exec")
    payload = {"cut138": image, "parent.py": parent, "verify.py": verifier}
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
    variant = sys.argv[1:2] == ["--cancel141"]
    package(*map(Path, sys.argv[2:] if variant else sys.argv[1:]), cancel141=variant)
