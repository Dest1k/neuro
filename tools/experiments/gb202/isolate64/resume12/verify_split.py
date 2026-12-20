"""Read-only acceptance of the two TCG traces, including fault identity and lease."""
import csv
from hashlib import sha256
import json
from pathlib import Path
import re
import sys


def require(test):
    if not test:
        raise ValueError("invalid split trace")


def read(n, data):
    # The counts describe these two archived traces, not live admission criteria.
    require(n in (1233, 1234))
    frozen = n == 1233
    tags = set("BRANCH CASE SYNC RUN PROBE RATE FAIL OPEN SPLIT FEED SLOPE RELAY "
               "ALIGNED PROTECT INDEPENDENT WITNESS STOP SEAL CLEAN BOUND5_END".split())
    rows = iter(line for line in data.decode().splitlines() if line.partition(" ")[0] in tags)

    def exact(expected):
        require(next(rows, None) == expected)

    def numbers(pattern):
        match = re.fullmatch(pattern, next(rows, ""))
        require(match)
        return tuple(map(int, match.groups()))

    def observation(kind):
        span, = numbers(rf"PROBE {kind} tick=10000 freq_scaled=0 net_scaled=0 state=5 flags=0x40 "
                        r"phase=0 queue_us=0 maxerror_us=16000000 stamp_span_ns=(\d+) safe=1")
        require(span < 500_000)

    exact(f"BRANCH clean=1 loss={int(frozen)}")
    exact("CASE fresh")
    exact("SYNC baseline b false")
    exact("RUN observe")
    observation("OBSERVE")
    exact("RUN baseline")
    observation("VIRGIN")
    observation("BASE")
    exact("PROBE BASELINE_OK")
    base = "RATE rc=5 tick=10000 freq=0 status=0x40 err=16000000"
    exact(base)
    exact("OPEN packet_bytes=1")
    exact("SPLIT timer_owner=independent relay_pinned=1 lease_ms=700")
    handshake, = numbers(r"FEED handshake_ns=(\d+)")
    require(handshake < 500_000_000)
    rate = next(rows, None)
    while rate == base:
        rate = next(rows, None)
    require(rate == "RATE rc=5 tick=10200 freq=-1966080 status=0x40 err=16000000")
    k, m, lo, hi, wall, boot = numbers(
        r"SLOPE active n=(\d+) low=1308753920 high=1308753920 mono=(\d+) "
        r"raw_min=(\d+) raw_max=(\d+) wall=(\d+) boot=(\d+)")
    require(k == 99 and 2_000_000_000 <= lo <= hi and hi-lo < 1_000_000)
    require(abs(wall-m) < 3_000_000 and abs(boot-m) < 1_000_000)
    require(lo * 1019969 <= m * 1000000 <= hi * 1019971 and m * 100 <= lo * 102)
    require(m * 100_000_000_000 <= lo * 102 * 999_999_497)
    if frozen:
        sent, = numbers(r"RELAY freeze_before_send=1 sent=(\d+)")
        age = None
    else:
        sent, age = numbers(r"RELAY refused_before_send=1 sent=(\d+) age_ns=(\d+)")
        require(age >= 50_000_000)
    lower, upper, sa, sb = numbers(r"ALIGNED raw_min=(\d+) raw_max=(\d+) start_span=(\d+) end_span=(\d+)")
    count, bad, stale, start, end, raw = numbers(
        r"PROTECT seen=(\d+) rejected=([01]) stale=([01]) start=(\d+) end=(\d+) "
        r"raw=(\d+) tick=10000 freq=0 state=5")
    require(count == sent == 27 and (bad, stale) == ((0, 1) if frozen else (1, 0)))
    require((start >= 700000000) == frozen and 0 < start < end < 1300000000)
    require(0 < lower <= upper == raw < 1300000000 and upper-lower == sa+sb and max(sa, sb) < 500000)
    require(end >= raw-1000000 and end*100 <= lower*102+100000000)
    if frozen:
        exact("INDEPENDENT frozen=1 expired=1 relay_exit=-1 relay_signal=9 client_exit=1")
    else:
        exact("INDEPENDENT frozen=0 expired=0 relay_exit=40 relay_signal=0 client_exit=1")
    sealed = "SEAL masked=6 jobs=0 main=0 restarts=0"
    exact("WITNESS source_process=alive")
    exact("STOP qclock=success")
    exact("SEAL guest_start_refused=2")
    exact(sealed)
    exact("SYNC orphan b false")
    for _ in range(2):
        exact("RUN observe")
        observation("OBSERVE")
    exact(sealed)
    exact("SYNC later b false")
    exact("CLEAN observation_only=1 writes=0 utc=0 gpu=0")
    exact("BOUND5_END rc=0")
    require(next(rows, None) is None)
    return dict(unit=n, frozen=frozen, age_ns=age, count=count, samples=k, trigger_ns=start, exit_ns=end,
                exit_raw_max_ns=upper, mono_ns=m, raw_min_ns=lo, raw_max_ns=hi,
                upper_millippm=(m*10**9+lo-1)//lo-10**9)


def main(root):
    with Path(__file__).with_name("split.csv").open() as f:
        manifest = list(csv.DictReader(f))
    require([r["units"] for r in manifest] == ["1233", "1234"])
    out = []
    for row in manifest:
        n = int(row["units"])
        log = root / "logs" / f"units{n}.log"
        data = log.read_bytes()
        require(sha256(data).hexdigest() == row["log_sha256"])
        for key, path in (("config", root / "src/config"), ("files", log.with_suffix(".files"))):
            require(sha256(path.read_bytes()).hexdigest() == row[key + "_sha256"])
        result = read(n, data)
        out.append(result)
        edits = [
            (b"lease_ms=700", b"lease_ms=7000"), (b"BOUND5_END rc=0", b"BOUND5_END rc=01"),
            (b"writes=0", b"writes=1"), (b"RELAY ", b"NONE "),
            (b"client_exit=1", b"client_exit=0"), (b"seen=27", b"seen=26"),
            (b"owner=independent", b"owner=same"), (b"source_process=alive", b"absent"),
            (b"INDEPENDENT ", b"FAIL "), (b"SEAL guest", b"NONE guest"),
            (b"PROBE VIRGIN ", b"NONE "), (b"PROBE BASE ", b"NONE "),
            (b"BRANCH clean=1", b"BRANCH clean=0"), (b"freq=-1966080", b"freq=-1966079"),
            (b"active n=99", b"active n=2"),
            (data, data.replace(b"seen=27", b"seen=10").replace(b"sent=27", b"sent=10")),
        ]
        for before, after in edits:
            changed = data.replace(before, after, 1)
            require(changed != data)
            try:
                read(n, changed)
            except ValueError:
                continue
            raise ValueError("mutation accepted")
    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main(Path(sys.argv[1]))
