"""Audit relative CPU checkpoints for the two archived DRAIN3 builds."""

import json
from hashlib import sha256
from pathlib import Path
from statistics import median

DATA = (
    Path(__file__).resolve().parents[3] / "docs" / "gb202-proof-drain3-20261218.jsonl"
)
DIGEST = "ada7a0f5eaf12c91fb37dc7619e023c33dc4774fbb4e9ac8942844a9082423ca"
PREFIXES = ("", "bad_", "replace_", "late_", "bad_late_", "burst_", "plain_")


def require(condition):
    if not condition:
        raise ValueError("inconsistent DRAIN3 evidence")


def check(row, prefix, index):
    invalid = prefix.startswith("bad_")
    early = prefix == "replace_"
    changed = early or "late" in prefix
    success = not (invalid or changed)
    count = index + int(success)
    burst = prefix == "burst_"
    require(row["index"] == index and row["jobs"] == 1 + changed)
    require(row["launches"] == row["next"] == index + 1)
    require(row["accepted"] == row["submits"] == count and row["tiles"] == count * 128)
    require(row["fatal"] == invalid and row["cancelled"] == (changed and not invalid))
    require(row["resumes"] == int(index or not invalid))
    require(row["lines"] == (1 + index if invalid else 4 + burst))
    require(row["bytes"] == (50 if burst else 25) and row["queued_at_capture"] == 0)
    require(row["denies"] == (2 if early else 4))
    require(
        0
        <= row["builder"]
        <= row["write_start"]
        <= row["written"]
        <= row["release_build"]
        <= row["ffi_in"]
        < row["capture_begin"]
    )
    require(
        row["capture_begin"]
        <= row["capture_end"]
        <= row["observed"]
        <= row["release_verify"]
        <= row["pre_verify"]
    )
    require(row["release_verify"] - row["observed"] >= 8_000_000)
    require(row["valid"] == (not early and not invalid))
    if early:
        require(
            all(
                row[k] is None
                for k in ("verify_in", "verify_out", "release_result", "settled")
            )
        )
    else:
        require(
            row["pre_verify"]
            <= row["verify_in"]
            < row["verify_out"]
            <= row["release_result"]
            <= row["settled"]
        )
    if invalid:
        require(all(row[k] is None for k in ("seen", "ack", "flushed")))
    else:
        require(row["capture_begin"] <= row["seen"] <= row["capture_end"])
        ready = row["pre_verify"] if early else row["settled"]
        require(ready <= row["ack"] <= row["flushed"])
    if success and prefix != "plain_":
        require(row["flushed"] <= row["ledger_begin"])
    else:
        require(row["ledger_begin"] is None)


def archived():
    raw = DATA.read_bytes()
    require(sha256(raw).hexdigest() == DIGEST)
    return [json.loads(line) for line in raw.splitlines()]


def interval(rows, start, end):
    values = [row[end] - row[start] for row in rows]
    return [min(values), median(values), max(values)]


def summarize(rows):
    report = []
    for run in (1, 2):
        data = [row for row in rows if row["run"] == run]
        require(len(data) == 70)
        for rep in range(1, 6):
            cases = [row for row in data if row["rep"] == rep]
            require(len(cases) == 14)
            for i, row in enumerate(cases):
                prefix = PREFIXES[i // 2]
                require(row["name"] == prefix + ("first", "second")[i % 2])
                check(row, prefix, i % 2)
        success = [row for row in data if row["accepted"] > row["index"]]

        report.append(
            {
                "run": run,
                "success": len(success),
                "cancelled": sum(r["cancelled"] for r in data),
                "fatal": sum(r["fatal"] for r in data),
                "write_to_seen_ns": interval(success, "written", "seen"),
                "barrier_ns": interval(success, "capture_end", "pre_verify"),
                "verify_ns": interval(success, "verify_in", "verify_out"),
                "write_to_ack_ns": interval(success, "written", "ack"),
            }
        )
    require(len(rows) == 140)
    return report


if __name__ == "__main__":
    print(json.dumps(summarize(archived()), indent=2))
