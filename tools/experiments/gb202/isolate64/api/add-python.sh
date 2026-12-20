#!/bin/bash
set -euo pipefail
umask 077
[[ $# == 1 && $EUID -ne 0 && $1 == /* ]]
exec env -i PATH=/usr/bin:/bin LC_ALL=C /usr/bin/python3 -IBS - "$1" <<'PY'
"""Private TCG tree only. Package-owned stdlib and ELF dependencies."""
import hashlib
import os
import re
import subprocess
import sys
from pathlib import Path

def require(ok, message):
    if not ok:
        raise SystemExit(f"add-python: {message}")

root = Path(sys.argv[1])
require(root == root.resolve(strict=True) and root.stat().st_uid == os.geteuid()
        and root.parent.name == "images" and re.fullmatch("units[0-9]+", root.name), "root")
require((root / "etc/sol-isolate2").read_bytes() == b"TCG_ONLY\n", "marker")
require(sys.version_info[:3] == (3, 14, 4), "interpreter version")
binary = Path("usr/bin/python3")
stdlib = Path("usr/lib/python3.14")
lib = Path("usr/lib/x86_64-linux-gnu")
for d in (binary.parent, lib, stdlib.parent):
    require((root/d).resolve(strict=True) == root/d, d)
require(not os.path.lexists(root/stdlib), "existing stdlib")
files = {binary: Path("/usr/bin/python3.14")}
for name in subprocess.check_output(
    ["dpkg-query", "-L", "libpython3.14-minimal", "libpython3.14-stdlib"], text=True
).splitlines():
    p = Path(name)
    if not p.is_relative_to(Path("/")/stdlib) or p.suffix not in (".py", ".so"):
        continue
    part = p.relative_to(Path("/")/stdlib)
    if part.parts[0] in ("test", "venv", "site-packages", "dist-packages", "__phello__"):
        continue
    if p.name.startswith(("site", "_site", "_test", "_ctypes_test", "_sysconfigdata",
                          "_distutils_system", "_remote_debugging", "xx", "_xxtest")):
        continue
    require(p == p.resolve(strict=True), p)
    files[p.relative_to("/")] = p

pending = [p for p in files.values() if p.suffix == ".so"] + [files[binary]]
seen = {}
while pending:
    elf = subprocess.check_output(["readelf", "-d", *pending], text=True)
    pending = []
    for dep in sorted(set(re.findall(r"\(NEEDED\).*?\[([^]]+)\]", elf))):
        require(re.fullmatch(r"[a-zA-Z0-9+_.-]+", dep) and dep not in (".", ".."), dep)
        key = lib/dep
        if key in seen:
            continue
        if os.path.lexists(root/key):
            src = root/key
            require(src.resolve(strict=True) == src, key)
        else:
            src = (Path("/")/key).resolve(strict=True)
            require(src.parent == Path("/")/lib, key)
            files[key] = src
        seen[key] = src
        pending.append(src)

manifest = hashlib.sha256()
hashes = {}
for key, src in sorted((files | seen).items()):
    require(src.is_file() and (src.stat().st_uid == 0 or src == root/key), src)
    digest = hashlib.sha256(src.read_bytes()).hexdigest()
    manifest.update(f"{digest}  /{key}\n".encode())
    hashes[key] = digest
    if key in files:
        require(not os.path.lexists(root/key) and (root/key).resolve() == root/key, key)
# units69 contains Ubuntu Noble libffi while plain unitsroot has no libffi.
expected = {
    "ee9ee2bf378de2585da3f281db6b6391b6351f2a587dd90e726ad032f75f08b0",
    "946298282c3c33f6e45543a1e8bee45fe15e9d3b9906ddded98a14058912e2d3",
}
require(manifest.hexdigest() in expected, manifest.hexdigest())
dirs = set()
for key, src in sorted(files.items()):
    dst = root/key
    if key.is_relative_to(stdlib):
        dirs.update(d for d in dst.parents if d.is_relative_to(root/stdlib))
    dst.parent.mkdir(parents=True, exist_ok=True)
    with dst.open("xb") as out:
        out.write(src.read_bytes())
    require(hashlib.sha256(dst.read_bytes()).hexdigest() == hashes[key], dst)
    dst.chmod(0o755 if key == binary else 0o644)
    os.utime(dst, (0, 0))
for d in dirs:
    d.chmod(0o755)
    os.utime(d, (0,0))
print(f"CPython 3.14.4 installed={len(files)} kept={len(hashes)-len(files)} sha256={manifest.hexdigest()}")
PY
