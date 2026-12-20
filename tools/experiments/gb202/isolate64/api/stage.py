"""Build the offline CLOCKAPI4 fixture from an already reconstructed source set.

Run python3 -IBS stage.py SOURCE NEW_DESTINATION. Each directory is the
package directory itself. The application is never imported or executed.
"""

import argparse
import hashlib
import os
import stat
from pathlib import Path

HERE = Path(__file__).resolve().parent
INPUT = "a28f786e111b1b6c1ac8cb83bfb68228a7b6388cf725157ca08e89ed2de0270c"
OUTPUT = "c864faace2dfdfb6ed3e51fb9938ffad73218bbd0fb8c3aa7d064bd01e2e57e2"
NAMES = (
    "__init__.py",
    "backends.py",
    "cli.py",
    "coordinator.py",
    "daemon.py",
    "gateway.py",
    "inference_profiles.py",
    "inference_proxy.py",
    "nvml_idle.py",
    "power.py",
)
# These are complete replacement lines. No original deployment literals.
LINES = {
    "backends.py": {
        25: 'TMUX_SOCKET = Path("/nonexistent/fixture/.server-control/miner-tmux.sock")',
        26: 'MINER_CONSOLE = Path("/nonexistent/fixture/.server-control/miner-console.log")',
        27: 'MINER_LOG_DIR = Path("/nonexistent/fixture/server-logs")',
        28: 'MINER_TARGET = "fixture-target"',
        29: 'WORKLOAD_UNIT = "fixture-workload.service"',
        47: 'MODEL_CONTAINER = "fixture-model"',
        48: 'MODEL_HEALTH = "http://127.0.0.1:38003/health"',
        49: 'MODEL_METRICS = "http://127.0.0.1:38003/metrics"',
        50: 'MODEL_INFO = "http://127.0.0.1:38003/get_server_info"',
    },
    "daemon.py": {
        22: 'MODEL_ID = "fixture-model"',
        23: "PUBLIC_PORT = 38002",
        178: '    public_server = ThreadingHTTPServer(("127.0.0.1", PUBLIC_PORT), _handler(coordinator, True))',
    },
    "inference_proxy.py": {
        30: 'LISTEN = ("127.0.0.1", 38001)',
        31: 'UPSTREAM = ("127.0.0.1", 38003)',
        230: '        b"Host: 127.0.0.1:38003",',
    },
}


def check(data: bytes, digest: str, label: str) -> bytes:
    if hashlib.sha256(data).hexdigest() != digest:
        raise ValueError(f"SHA-256 mismatch for {label}")
    return data


def verified_file(path: Path, digest: str) -> bytes:
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    with os.fdopen(os.open(path, flags), "rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise ValueError("expected regular file")
        return check(stream.read(1_000_000), digest, path.name)


def manifest(name: str, digest: str) -> dict[str, str]:
    text = verified_file(HERE / name, digest).decode("ascii")
    entries = {}
    for filename, line in zip(NAMES, text.splitlines(), strict=True):
        sha, listed = line.split("  ")
        if listed != filename:
            raise ValueError("unexpected manifest entry")
        entries[filename] = sha
    return entries


def stage(source: Path, destination: Path) -> None:
    inputs = manifest("INPUT.sha256", INPUT)
    outputs = manifest("OUTPUT.sha256", OUTPUT)
    if source.is_symlink() or {p.name for p in source.iterdir()} != set(NAMES):
        raise ValueError("source must contain exactly the ten expected files")
    if destination.parent.resolve(strict=True).is_relative_to(
        source.resolve(strict=True)
    ):
        raise ValueError("destination inside source")
    payload = {}
    for name in NAMES:
        raw = verified_file(source / name, inputs[name])
        lines = raw.splitlines(keepends=True)
        for number, replacement in LINES.get(name, {}).items():
            lines[number - 1] = replacement.encode("ascii") + b"\n"
        payload[name] = check(b"".join(lines), outputs[name], name)

    # All input and output digests must match before the first write.
    destination.mkdir(mode=0o700, exist_ok=False)
    for name in NAMES:
        path = destination / name
        with path.open("xb") as stream:
            stream.write(payload[name])
        verified_file(path, outputs[name])
    if {p.name for p in destination.iterdir()} != set(NAMES):
        raise ValueError("destination changed during staging")


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    try:
        stage(args.source, args.destination)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print("Verified 10 input and 10 output files")
