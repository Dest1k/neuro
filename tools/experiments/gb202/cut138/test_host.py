# SPDX-License-Identifier: MIT
"""Replay every prefix through the real coordinator and folded journal on CPU."""
import json
from pathlib import Path
import runpy
import struct
import sys
import tempfile


root = Path(__file__).resolve().parent
helpers = runpy.run_path(str(root.parent / "burst137/test_host.py"))
invoke, checkpoint, need = (helpers[k] for k in ("invoke", "checkpoint", "need"))
check = runpy.run_path(str(root / "verify.py"))["check"]


def folded(path, cancelled):
    body = checkpoint(path)
    need(body[0] == 4 and struct.unpack("<I7Q", body[-60:]) ==
         (0, 64 - cancelled, 0, cancelled, 0, 0, 0, 0), "wrong outcomes")


def main():
    build = Path(sys.argv[1]).resolve(strict=True)
    host = build / "cut138_host"
    need(not host.is_symlink() and "NEURO_ENABLE_CUDA:BOOL=OFF" in
         (build / "CMakeCache.txt").read_text().splitlines(), "host only")
    image = host.read_bytes()
    need(b"BUFFER17_FAULT\0" in image and b"--isolated-pair\0" not in image, "model only")
    with tempfile.TemporaryDirectory(prefix="cut138-") as directory:
        temp = Path(directory).resolve()
        for width in (2, 4, 8, 16):
            for prefix in range(1, width):
                path = temp / f"{width}-{prefix}"
                raw, pid, start, end = invoke(host, path, (width, prefix))
                opts = dict(width=width, prefix=prefix, pid=pid, start_ns=start, end_ns=end, model=True)
                result = check(raw, **opts)
                need(result["second"]["cancelled"] == width-prefix, "wrong cancelled count")
                folded(path / "first", 1)
                folded(path / "second", width-prefix)
                for key, bad in (("completed", 64), ("cancelled", 0), ("pending", False),
                                 ("first_index", 16+prefix), ("blocked", 0), ("prefix", True)):
                    data = json.loads(raw)
                    data["second"][key] = bad
                    try:
                        check(json.dumps(data).encode()+b"\n", **opts)
                    except ValueError:
                        continue
                    raise AssertionError(key)
        # With no in-flight work at the interrupt, there is no measured pair.
        # The second journal still has the exact slots before the fold.
        for prefix in (1, 15):
            path = temp / f"no-pending-{prefix}"
            invoke(host, path, (16, prefix), fault="ready2", code=3)
            folded(path / "first", 1)
            raw = checkpoint(path / "second")
            slot = struct.Struct("<6BQI")
            states = [(1, 3)] * (16+prefix) + [(1, 4)] * (16-prefix) + [(0, 1)] * 32
            need(raw[0] == 1 and list(slot.iter_unpack(raw[-64*slot.size:]))
                 == [(*state, 0, 0, 0, 0, 0, 0) for state in states], "wrong suffix")
        invoke(host, temp / "fault", (16, 1), fault="sync", code=2)
        invoke(host, temp / "early", (16, 15), reply=b"X", code=2)
    print("CUT138 CPU OK, 26 interrupted groups, counts, recovery, faults and BCEXIT7")


if __name__ == "__main__":
    main()
