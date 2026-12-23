# SPDX-License-Identifier: MIT
"""Check CUT138 closed copies on the CPU model. Positions belong to the trace."""
from hashlib import sha256
from pathlib import Path
import runpy
import struct
import sys
import tempfile


source = Path(__file__).resolve().parent
journal = runpy.run_path(str(source / "journal_cut.py"))
host_tools = runpy.run_path(str(source / "test_host.py"))
invoke, need = host_tools["invoke"], host_tools["need"]
verify = journal["verify"]
names = ("template", "first", "second")


def main():
    build = Path(sys.argv[1]).resolve(strict=True)
    b3 = journal["checksum"](sys.argv[2])
    host = build / "cut138_host"
    need(not host.is_symlink() and "NEURO_ENABLE_CUDA:BOOL=OFF" in
         (build / "CMakeCache.txt").read_text().splitlines(), "host build required")
    image = host.read_bytes()
    need(b"BUFFER17_FAULT\0" in image and b"--isolated-pair\0" not in image, "CPU model only")

    with tempfile.TemporaryDirectory(prefix="cut138-journals-") as directory:
        root = Path(directory).resolve()
        for width in (2, 4, 8, 16):
            for prefix in range(1, width):
                path = root / f"{width}-{prefix}"
                invoke(host, path, (width, prefix))
                before = {p.name: p.read_bytes() for p in path.iterdir()}
                result = verify(path, b3, width=width, prefix=prefix)
                count = width - prefix
                need(result["first"] == dict(completed=63, cancelled=1) and
                     result["second"] == dict(completed=64-count, cancelled=count),
                     "wrong per-arm accounting")
                need(result["repeated_job"] is True and result["pool_acceptance_checked"] is False,
                     "unexpected independent credit")
                need(result["sha256"] == {n: sha256(before[n]).hexdigest() for n in names},
                     "wrong checkpoint hashes")
                need(before == {p.name: p.read_bytes() for p in path.iterdir()}, "modified inputs")

        def reject(path, width, prefix, label):
            try:
                verify(path, b3, width=width, prefix=prefix)
            except ValueError:
                return
            raise AssertionError(label)

        # Both 16/9 and 8/1 have seven cancellations. A matching count must
        # not allow a frame from another run with a different ledger root.
        original = {n: (root / "16-9" / n).read_bytes() for n in names}
        copies = root / "copies"
        copies.mkdir()
        for n in names:
            (copies / n).write_bytes(original[n])
        need(verify(copies, b3, width=16, prefix=9) ==
             verify(root / "16-9", b3, width=16, prefix=9), "closed copies")
        reject(copies, 16, 10, "different cancelled count")
        for width, prefix in ((7, 0), (9, 2), (8, True), (8.0, 1), (16, 9.0), (16, 16)):
            reject(copies, width, prefix, "invalid geometry")
        reject(root / "2-1", 2, False, "boolean prefix")
        burst = runpy.run_path(str(source.parent / "burst137/journal_pair.py"))
        try:
            burst["verify"](root / "2-1", b3)
        except ValueError:
            pass
        else:
            raise AssertionError("BURST137 accepted a CUT138 pair with identical counts")

        def bad_frame(name, data, label):
            (copies / name).write_bytes(data)
            reject(copies, 16, 9, label)
            (copies / name).write_bytes(original[name])

        for name in names:
            bad_frame(name, (root / "8-1" / name).read_bytes(), "foreign " + name)
            raw = original[name]
            bad_frame(name, raw[:-1] + bytes([raw[-1] ^ 1]), "checksum " + name)

        for name in ("first", "second"):
            # Change only this arm. Preserve the total and seal the changed
            # FOLD26 frame correctly so checksum verification alone passes.
            changed = bytearray(original[name])
            counts = list(struct.unpack_from("<7Q", changed, -32 - 56))
            counts[0] -= 1
            counts[2] += 1
            struct.pack_into("<7Q", changed, -32 - 56, *counts)
            changed[-32:] = b3(b"neuro/miner-ledger/frame/v1" + changed[12:-32])
            bad_frame(name, changed, "wrong folded counts in " + name)

        for fault in ("ready", "ready2"):
            path = root / fault
            invoke(host, path, (16, 9), fault=fault, code=3)
            # Strip lock files as for a real archive. The open series itself
            # must prevent a successful report, independent of lock layout.
            for name in names:
                (copies / name).write_bytes((path / name).read_bytes())
            reject(copies, 16, 9, "unfolded " + fault)
    print("CUT138 journals OK, 26 CPU cases, counts, checksums, foreign frames and race exits")


if __name__ == "__main__":
    main()
