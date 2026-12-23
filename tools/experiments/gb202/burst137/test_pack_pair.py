# SPDX-License-Identifier: MIT
"""Check the exact operator files with the CPU model and synthetic observations."""
import json
from pathlib import Path
import runpy
import sys
import tempfile

here = Path(__file__).resolve().parent
sim = runpy.run_path(str(here / "test_host.py"))
check = runpy.run_path(str(here / "verify.py"))["check"]
need = sim["need"]


def test(kit, build):
    env = {"__name__": "validator"}
    code = (kit / "verify.py").read_bytes()
    exec(compile(code, "verify.py", "exec"), env)
    host = build / "burst137_host"
    need(not host.is_symlink() and "NEURO_ENABLE_CUDA:BOOL=OFF" in
         (build / "CMakeCache.txt").read_text().splitlines(), "host build required")
    with tempfile.TemporaryDirectory() as folder:
        for i, widths in enumerate(((1, 2), (2, 1))):
            path = Path(folder) / str(i)
            raw, pid, start, end = sim["invoke"](host, path, widths)
            sim["check_ledger"](path)
            params = dict(widths=widths, pid=pid, start_ns=start, end_ns=end)
            need(env["check"](raw, model=True, **params) == check(raw, model=True, **params),
                 "model report mismatch")
            # Exercise the physical context parser separately. No production
            # trace is changed or saved. The fixture exists only in this test.
            obj = json.loads(raw)
            obj["backend"] = "sm120"
            trace = json.dumps(obj).encode() + b"\n"
            contexts = []
            for slot in ("first", "second"):
                sampled = obj[slot]["sampled_ns"]
                for pos in (sampled + 1, sampled + 3):
                    contexts.append(json.dumps([pos, pos+1, [[pid, 4096], None, None, None]]).encode()+b"\n")
            contexts.append(json.dumps([end-1, end, [None]*4]).encode()+b"\n")
            expected = check(trace, contexts=contexts, **params)
            need(env["check"](trace, contexts=contexts, **params) == expected, "observation mismatch")
            for rows, kw in [(contexts[:-1], {}), (contexts[1:], {}), (contexts, {"pid": pid+1}),
                             (contexts, {"widths": widths[::-1]})]:
                try:
                    env["check"](trace, contexts=rows, **(params | kw))
                except ValueError:
                    continue
                raise AssertionError("incorrect observation accepted")
    print("Flat verifier agrees in both directions. Missing release, missing sample, wrong PID and order refused.")


if __name__ == "__main__":
    test(*[Path(p).resolve(strict=True) for p in sys.argv[1:]])
