"""Read-only AUTH2 guard evidence and independent slope check from private logs."""
import csv
import hashlib
import json
from pathlib import Path
import re
import sys


def check(ok):
    if not ok:
        raise ValueError("inconsistent AUTH2 evidence")


def verify(rows, unit):
    for line in ("PROBE BASELINE_OK", "BOUND5_END rc=0"):
        check(rows.count(line) == 1)
    check(not any("FAIL " in x or "QUARANTINE" in x or "RETURN_OK" in x for x in rows))
    obs = [s for s in rows if s.startswith("PROBE OBSERVE")]
    check(len(obs) == (2 if unit == 1222 else 3))
    for line in obs:
        m = re.fullmatch(r"PROBE OBSERVE tick=10000 freq_scaled=0 net_scaled=0 state=5 flags=0x40 "
                         r"phase=0 queue_us=0 maxerror_us=16000000 stamp_span_ns=(\d+) safe=1", line)
        check(m and int(m[1]) < 500_000)
    if unit == 1222:
        boot = "BOOT normal_cap=2000 predicate=closed fast_pid=0 runtime_fast=absent"
        events = [r for r in rows if r.startswith(("PROBE OBSERVE", "PROBE BASELINE_OK",
                                                  "BOOT ", "BOUND5_END "))]
        check(events == [obs[0], "PROBE BASELINE_OK", boot, obs[1], "BOUND5_END rc=0"])
        check(not any(x.startswith(("SLOPE ", "RATE ", "BRAKE ")) for x in rows))
        return dict(unit=unit, accelerated=False)
    check(unit in (1220, 1221))
    seq = ["PROBE BASELINE_OK", "SLOPE active ", "BRAKE ", "STOP qclock=success",
           "SEAL guest_start_refused=2", "SEAL masked=6 jobs=0 main=0 restarts=0",
           "SYNC orphan b false", "PROBE OBSERVE ", "PROBE OBSERVE ",
           "SEAL masked=6 jobs=0 main=0 restarts=0", "SYNC later b false",
           "CLEAN observation_only=1 writes=0 utc=0 gpu=0", "BOUND5_END rc=0"]
    pos = rows.index(seq[0])
    relevant = [x for x in rows[pos:] if x.startswith(tuple(seq))]
    check(len(relevant) == len(seq) and all(x.startswith(y) for x, y in zip(relevant, seq)))
    slope = re.fullmatch(r"SLOPE active n=(\d+) low=1308753920 high=1308753920 mono=(\d+) "
                         r"raw_min=(\d+) raw_max=(\d+) wall=(\d+) boot=(\d+)", relevant[1])
    check(slope)
    n, m, lo, hi, wall, boot = map(int, slope.groups())
    check(n > 1 and 2_000_000_000 <= lo <= hi and abs(wall-m) < 3_000_000 and abs(boot-m) < 1_000_000)
    check(lo * 1019969 <= m * 1000000 <= hi * 1019971 and m * 100 <= lo * 102)
    brake = re.fullmatch(r"BRAKE loss=([01]) expiry=([01]) start=(\d+) end=(\d+) raw=(\d+) "
                         r"tick=10000 freq=0 state=5", relevant[2])
    check(brake)
    loss, expiry, start, end, raw = map(int, brake.groups())
    check((loss, expiry) == ((1, 0) if unit == 1220 else (0, 1)))
    check((start >= 700_000_000) == bool(expiry) and 0 < start < end < 1_300_000_000)
    # Same combined-interval envelope as review.py, including the 1 ms
    # allowance for the acquisition brackets. Both sides must be plausible.
    check(0 < raw < 1_300_000_000)
    check(-100 * raw - 10**12 <= (end - raw) * 1_000_000 <= 20_000 * raw + 10**12)
    return dict(unit=unit, active_samples=n, mono_ns=m, raw_min_ns=lo, raw_max_ns=hi,
                trigger_ns=start, exit_ns=end, raw_exit_ns=raw, loss=loss, expiry=expiry)


def main(root):
    with Path(__file__).with_name("fast-observations.csv").open() as f:
        manifest = {int(r["units"]): r for r in csv.DictReader(f)}
    check(len({manifest[n]["files_sha256"] for n in range(1220, 1223)}) == 1)
    results = []
    for unit in range(1220, 1223):
        data = (root / "labguard" / "logs" / f"units{unit}.log").read_bytes()
        check(hashlib.sha256(data).hexdigest() == manifest[unit]["log_sha256"])
        rows = data.decode().splitlines()
        results.append(verify(rows, unit))
        for marker in (["BOOT "] if unit == 1222 else ["BRAKE ", "SLOPE ", "CLEAN "]):
            try:
                verify([s for s in rows if not s.startswith(marker)], unit)
            except ValueError:
                continue
            raise ValueError("lost observation accepted")
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main(Path(sys.argv[1]))
