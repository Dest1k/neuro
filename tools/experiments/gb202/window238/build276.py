#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Build a fixed synthetic reader from the unmodified upstream 1.0.9 archive.

Run in an empty scratch directory. Supply the verified local tarball. No
downloads, installation, service actions or invocation of the resulting reader.
"""
from hashlib import sha256
from pathlib import Path
import os
import shlex
import subprocess
import sys

UPSTREAM = "a3c304cd9ba061239ee0474f9afb938a9bb99d89b960246f66f0c3a0a85e14cd"


def build(archive):
    directory = Path("nftables-1.0.9")
    output = Path("render276").absolute()
    if directory.exists() or output.exists() or sha256(archive.read_bytes()).hexdigest() != UPSTREAM:
        raise ValueError("need a fresh directory and the verified upstream archive")
    subprocess.run(["tar", "-xJf", str(archive)], check=True)
    file = directory / "src/datatype.c"
    code = file.read_text()
    # Use the upstream unsigned decimal fallback for this datatype alone.
    old = "cgroup_path = cgroupv2_get_path(SYSFS_CGROUPSV2_PATH, id);"
    if code.count(old) != 1:
        raise ValueError("unexpected formatter")
    file.write_text("extern int render276_ids;\n" + code.replace(old,
        "cgroup_path = render276_ids ? NULL : cgroupv2_get_path(SYSFS_CGROUPSV2_PATH, id);"))
    subprocess.run(["./configure", "--disable-shared", "--enable-static",
                    "--disable-debug", "--without-cli", "--disable-man-doc"],
                   cwd=directory, check=True)
    subprocess.run(["make", "-C", "src", "-j4", "libnftables.la"], cwd=directory, check=True)
    flags = shlex.split(os.environ.get("CFLAGS", "-O2"))
    ldflags = shlex.split(os.environ.get("LDFLAGS", ""))
    main = Path(__file__).resolve().with_name("render276.c")
    subprocess.run([*shlex.split(os.environ.get("CC", "cc")), *flags, "-Iinclude",
                    str(main), "src/.libs/libnftables.a", *ldflags, "-lnftnl", "-lmnl",
                    "-lgmp", "-Wl,-z,relro,-z,now", "-pie", "-o", str(output)],
                   cwd=directory, check=True)
    print(sha256(output.read_bytes()).hexdigest(), output.name)


if __name__ == "__main__":
    build(Path(sys.argv[1]))
