# SPDX-License-Identifier: MIT
"""Check real --simulate checkpoints and independently rechecksummed bad inputs."""
from hashlib import sha256
from pathlib import Path
import runpy
import sys
import tempfile


source = Path(__file__).resolve().parent
journal = runpy.run_path(str(source / "journal_pair.py"))
invoke = runpy.run_path(str(source / "test_host.py"))["invoke"]
need, verify = journal["need"], journal["verify"]


def main():
    build = Path(sys.argv[1]).resolve(strict=True)
    b3 = journal["checksum"](sys.argv[2])
    host = build / "burst137_host"
    need(not host.is_symlink() and "NEURO_ENABLE_CUDA:BOOL=OFF" in
         (build / "CMakeCache.txt").read_text().splitlines(), "host build required")
    image = host.read_bytes()
    need(b"BUFFER17_FAULT\0" in image and b"--isolated-pair\0" not in image, "host model only")

    with tempfile.TemporaryDirectory(prefix="burst137-journals-") as directory:
        root = Path(directory).resolve()
        for width in (2, 4, 8, 16):
            for pair in ((1, width), (width, 1)):
                path = root / f"{pair[0]}-{pair[1]}"
                invoke(host, path, pair)
                before = {p.name: p.read_bytes() for p in path.iterdir()}
                result = verify(path, b3)
                need(result["per_arm"] == {"completed": 63, "cancelled": 1}
                     and result["repeated_job"] and not result["pool_acceptance_checked"],
                     "double credit or lost cancellation")
                need(result["sha256"] == {k: sha256(before[k]).hexdigest()
                     for k in journal["NAMES"]}, "wrong file digests")
                need(before == {p.name: p.read_bytes() for p in path.iterdir()}, "modified inputs")

        copies = root / "copies"
        copies.mkdir()
        original = {name: before[name] for name in journal["NAMES"]}
        for name, blob in original.items():
            (copies / name).write_bytes(blob)
        need(verify(copies, b3) == result, "closed copies")

        def reject(label):
            try:
                verify(copies, b3)
            except ValueError:
                return
            raise AssertionError(label)

        def change(name, blob):
            (copies / name).write_bytes(blob)
            reject(name)
            (copies / name).write_bytes(original[name])

        def reseal(blob, position):
            out = bytearray(blob)
            out[position] ^= 1
            out[-32:] = b3(journal["FRAME"] + out[12:-32])
            return out

        for name, blob in original.items():
            change(name, blob[:-1] + bytes([blob[-1] ^ 1]))
            change(name, blob + blob)
            change(name, reseal(blob, 13 + len(journal["JOB"])))  # different root
        change("template", reseal(original["template"], -33))  # dirty reservation
        change("first", original["template"])  # open series
        change("second", (root / "1-2" / "second").read_bytes())  # different run
        for offset in range(7):
            # Even equal, correctly checksummed arms cannot authorize a wrong fold.
            damaged = reseal(original["first"], -32 - (7 - offset) * 8)
            for name in ("first", "second"):
                (copies / name).write_bytes(damaged)
            reject(f"outcome {offset}")
        for name in ("first", "second"):
            (copies / name).write_bytes(original[name])
        (copies / "first.cold").touch()
        reject("unaccounted cold page")
        (copies / "first.cold").unlink()
        (copies / "second").unlink()
        reject("missing arm")
        (copies / "second").hardlink_to(copies / "first")
        reject("reused file")
        (copies / "second").unlink()
        (copies / "second").symlink_to(copies / "first")
        reject("symlink")
    print("BURST137 journals OK, 8 ordered CPU pairs, checksum, initial plan, FOLD26 and negative cases")


if __name__ == "__main__":
    main()
