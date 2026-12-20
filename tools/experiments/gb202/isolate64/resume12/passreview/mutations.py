"""Semantic rejection checks in memory, without relying on SHA-256 rejection."""

from pathlib import Path
import json
import re
import runpy

api = runpy.run_path(str(Path(__file__).with_name("review.py")))
require = api["require"]


def changes(unit, data):
    yield data + data
    yield data.split(b"FINAL elapsed")[0]
    for old, new in (
        (b"STOP qclock=success", b"STOP qclock=failed"),
        (b"SYNC orphan b true", b"SYNC orphan b false"),
        (b"FIRST tick=10000", b"FIRST tick=10020"),
        (b"AFTER_EXIT tick=10000 freq_scaled=0", b"AFTER_EXIT tick=10000 freq_scaled=1"),
        (b"modes=0x1014", b"modes=0x5016"),
        (b"rate_write=0", b"rate_write=1"),
        (b"flags=0x40", b"flags=0x2040"),
        (b"READS n=15", b"READS n=14"),
        (b"RUN audit", b"RUN restore"),
        (b"SYNC later b false", b"SYNC later b true"),
        (b"STOCK", b"EXTRA") if unit == 1218 else (b"RUN audit", b"RUN audit\nRUN audit"),
    ):
        yield data.replace(old, new, 1)
    for field in (b"first", b"deadline", b"decision", b"age_ns", b"received", b"dispatch",
                  b"effect_exit", b"wall_step_s", b"delivered", b"read_done", b"full_ns",
                  b"margin_ns", b"spent", b"syscall_exit", b"exact_args", b"inner", b"fourth",
                  b"reaped", b"frames", b"eof", b"low", b"raw_min", b"wall"):
        yield re.sub(rb"\b" + field + rb"=-?\d+", field + b"=0", data, count=1)
    for field in (b"gpu", b"utc", b"old_verified", b"audit_writes", b"cancel"):
        yield data.replace(field + b"=0", field + b"=1", 1)
    yield re.sub(rb"accepted=[01]", b"accepted=1" if unit == 1219 else b"accepted=0", data, count=1)
    yield re.sub(rb"stamps=\d+", b"stamps=1", data, count=1)
    if unit == 1217:
        yield data.replace(b"FAIL supervisor", b"PASSBACK active=1\nFAIL supervisor")
        yield data.replace(b"rc=2", b"rc=0")
    elif unit == 1218:
        yield data.replace(b"START immediate=0", b"START immediate=1")
        yield data.replace(b"one_use=1", b"one_use=0")
        yield data.replace(b"cap=2000", b"cap=2100")
        yield data.replace(b"runtime_fast=absent", b"runtime_fast=present")
        yield data.replace(b"n=26 tick", b"n=27 tick")
        yield data.replace(b"freq=-5235", b"freq=-5234", 1)
        yield data.replace(b"freq=0 scaled=131072000", b"freq=1 scaled=131072001", 1)
        yield re.sub(rb"receipt_age_ns=\d+", b"receipt_age_ns=1300000000", data)
        yield re.sub(rb"remaining_ns=\d+", b"remaining_ns=950000000", data)
    else:
        yield data.replace(b"BOUND5_END", b"HANDOVER remaining_ns=850000000\nBOUND5_END")
        yield data.replace(b"retry=0", b"retry=1")
        yield data.replace(b"writer_rc=137", b"writer_rc=0")


if __name__ == "__main__":
    counts = {}
    for unit, data, _ in api["logs"]():
        count = 0
        for mutated in changes(unit, data):
            require(mutated != data, f"mutation not applied {unit} #{count + 1}")
            try:
                api["verify"](mutated, unit)
            except ValueError:
                count += 1
            else:
                raise RuntimeError(f"mutation accepted {unit} #{count + 1}")
        counts[unit] = count
    print(json.dumps({"rejected": counts, "total": sum(counts.values())}))
