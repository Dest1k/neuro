# SPDX-License-Identifier: MIT
"""Build a relocatable read-only mount for an isolated r43 frontend, offline."""
import argparse
import hashlib
from pathlib import Path

# bridge244/ at d2f7639773139075587fd3abd2b791c09eee68e5.
FILES = {
    "bridge244.py": "e4cc37be5f7661ee300757bc6919e1947f694611f141aa4b5d3f3886920aed05",
    "startup263.py": "13f25987c64cd54dbd7373ca59065f5ec304363136a09d0142af7958bf753375",
    "startup263_plugin.py": "2571b7da5119f5c8a9dc1f4ea01cd4de5b205e6ca74f9486ebfe76d53845dc55",
}
DIST = "neuro_startup263-0.1.dist-info"
META = {
    DIST + "/METADATA": b"Metadata-Version: 2.1\nName: neuro-startup263\nVersion: 0.1\n\n",
    DIST + "/entry_points.txt": (b"[vllm.stat_logger_plugins]\n"
                                 b"startup263 = startup263_plugin:Startup263StatLogger\n"),
}


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def build(source, dest):
    """Emit only the lazy entry point. Never install into the base image."""
    data = dict(META)
    for name, expected in FILES.items():
        raw = (source / name).read_bytes()
        if digest(raw) != expected:
            raise ValueError(f"source mismatch {name}")
        data[name] = raw
    data["reader359.py"] = Path(__file__).with_name("reader359.py").read_bytes()
    manifest = "".join(f"{digest(data[name])}  {name}\n" for name in sorted(data)).encode()
    # Reserve the destination with mkdir. An incomplete tree is never valid.
    dest.mkdir(mode=0o700)
    (dest / DIST).mkdir()
    for name, raw in data.items():
        with (dest / name).open("xb") as f:
            f.write(raw)
    with (dest / "SHA256SUMS").open("xb") as f:
        f.write(manifest)
    return digest(manifest)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("dest", type=Path)
    args = parser.parse_args()
    print(build(args.source, args.dest))
