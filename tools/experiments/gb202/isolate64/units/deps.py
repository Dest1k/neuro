"""Populate only shared objects of the selected guest binaries. No ELF execution."""

import hashlib
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

here = Path(__file__).resolve().parent
r = Path(sys.argv[1])
assert (
    r == r.resolve()
    and r.parent == here.parent / "images"
    and re.fullmatch("units[0-9]+", r.name)
)
assert os.geteuid() != 0 and (r / "etc/sol-isolate2").read_text() == "TCG_ONLY\n"
prefix = Path("usr/lib/x86_64-linux-gnu")
vendor = here / sys.argv[2]
assert vendor.parent == here and vendor.is_dir()
todo = [r / "usr/lib/systemd" / name for name in ("systemd", "systemd-executor")]
todo.extend(r / "usr/bin" / name for name in ("systemctl", "busctl", "dbus-daemon"))
seen = set()
dest = r / prefix
dest.mkdir(parents=True, exist_ok=True)
while todo:
    exe = todo.pop()
    d = subprocess.check_output(
        ["readelf", "-d", str(exe)],
        text=True,
        env={"LC_ALL": "C", "PATH": "/usr/bin:/bin"},
    )
    for entry in re.findall(r"NEEDED.*?\[([^]]+)\]", d):
        assert re.fullmatch("[a-zA-Z0-9_+.-]+", entry)
        if entry in seen:
            continue
        seen.add(entry)
        parent = (
            prefix / "systemd"
            if entry.startswith(("libsystemd-core-", "libsystemd-shared-"))
            else prefix
        )
        src = vendor / parent / entry
        source = "package"
        if not src.is_file():
            src = Path("/") / parent / entry
            source = "host-lib"
        target = r / parent / entry
        target.parent.mkdir(exist_ok=True)
        assert (
            not target.exists()
            and not target.is_symlink()
            and target.resolve() == target
        )
        shutil.copyfile(src, target)
        target.chmod(0o755)
        print(source, entry, hashlib.sha256(target.read_bytes()).hexdigest())
        todo.append(target)
