"""Audit trusted, locally built Linux cycle-1 binaries. No GPU or network required."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess

CUDA = ("neuro_miner", "neuro_mma_probe", "neuro_fullk_probe", "neuro_pearl_probe",
        "neuro_noise_probe", "neuro_attempt_cuda_bench", "neuro_pool_replay_client_cuda")
HOST = ("neuro_pearl_proof", "pearl-proof-check")
TLS = {"libcrypto.so.3", "libssl.so.3"}
ALLOWED = TLS | {"libgcc_s.so.1", "libm.so.6", "libc.so.6", "libstdc++.so.6",
                 "libgomp.so.1", "ld-linux-x86-64.so.2"}


def run(*cmd):
    env = dict(PATH=os.environ["PATH"], LC_ALL="C", CUDA_VISIBLE_DEVICES="")
    return subprocess.check_output(cmd, env=env, text=True, timeout=30, stderr=subprocess.STDOUT)


def audit(name, elf, cubins):
    def require(ok, message):
        if not ok:
            raise ValueError(f"{name}: {message}")

    require("ELF64" in elf and "Advanced Micro Devices X86-64" in elf, "expected ELF64 x86-64")
    require("Requesting program interpreter: /lib64/ld-linux-x86-64.so.2]" in elf, "interpreter")
    require("(RPATH)" not in elf and "(RUNPATH)" not in elf, "embedded library path")
    libs = set(re.findall(r"\(NEEDED\).*?\[([^]]+)\]", elf))
    require("libc.so.6" in libs and libs <= ALLOWED, f"invalid dependencies {sorted(libs)}")
    if name == "neuro_miner":
        require(TLS <= libs, "OpenSSL support missing")
    result = {"needed": sorted(libs)}
    for family, limit in (("GLIBC", (2, 39)), ("GLIBCXX", (3, 4, 33))):
        versions = re.findall(rf"\b{family}_([0-9]+(?:\.[0-9]+)+)", elf)
        if versions:
            highest = max(tuple(map(int, v.split("."))) for v in versions)
            require(highest <= limit, f"unsupported {family} {highest}")
            result[family] = ".".join(map(str, highest))
        elif family == "GLIBC":
            raise ValueError(f"{name}: missing GLIBC version")
    if name in CUDA:
        images = [line for line in cubins.splitlines() if line.strip()]
        require(images and all(re.fullmatch(r"ELF file\s+\d+: .*\.sm_120\.cubin", line)
                               for line in images), "expected native SM120 images")
        result["sm120_images"] = len(images)
    return result


def check(directory, sysroot, cuobjdump):
    root = sysroot.resolve(strict=True)
    libdir = root / "usr/lib/x86_64-linux-gnu"
    loader = libdir / "ld-linux-x86-64.so.2"
    loader.resolve(strict=True).relative_to(root)
    results = {}
    for name in CUDA + HOST:
        path = directory / name
        if not path.is_file() or path.is_symlink() or not os.access(path, os.X_OK):
            raise ValueError(f"{name}: expected a regular executable")
        path = path.resolve()
        elf = run("readelf", "-WhldV", path)
        cubins = run(cuobjdump, "--list-elf", path) if name in CUDA else ""
        entry = audit(name, elf, cubins)
        listing = run(loader, "--inhibit-cache", "--library-path", libdir, "--list", path)
        resolved = dict(re.findall(r"^\s*(\S+) => (\S+) \(0x[0-9a-f]+\)", listing, re.M))
        for target in resolved.values():
            Path(target).resolve(strict=True).relative_to(root)
        if not set(entry["needed"]) <= {Path(p).name for p in resolved} | {loader.name}:
            raise ValueError(f"{name}: unresolved target libraries")
        entry["sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
        results[name] = entry
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bin", type=Path, required=True)
    parser.add_argument("--sysroot", type=Path, required=True)
    parser.add_argument("--cuobjdump", default="cuobjdump")
    args = parser.parse_args()
    print(json.dumps(check(args.bin, args.sysroot, args.cuobjdump), indent=2, sort_keys=True))
