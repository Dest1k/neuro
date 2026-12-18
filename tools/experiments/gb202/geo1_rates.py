"""Compare two mirrored RATE1 series. Offline reports never authorize a hardware run."""

import argparse
import hashlib
import json
import math
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from attempt_profile import timings
from experiments.gb202 import rates as bct

MODES = bct.ORDER
BASELINE = (1536, 5120)
GEO1 = (1536, 6016)
SCHEMA = "neuro.geo1_rate_pair.v1"
HEX64 = re.compile(r"[0-9a-f]{64}")
MAC_PER_TILE = 128 * 4096


class RateError(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise RateError(message)


def ratio(numerator, denominator, name):
    require(numerator > 0 and denominator > 0, f"{name}: nonpositive ratio input")
    result = numerator / denominator
    require(math.isfinite(result) and result > 0, f"{name}: invalid ratio")
    return result


def canonical(value):
    # Also distinguish true from 1, and reject nonfinite JSON values.
    return json.dumps(value, sort_keys=True, allow_nan=False)


def profile(sample, attempts, elapsed):
    lines = sample["nstep_lines"]
    require(
        type(lines) is list
        and lines
        and all(
            type(line) is str and re.fullmatch(r"NSTEP2(?: [0-9]{1,19})+", line)
            for line in lines
        ),
        "expected individual NSTEP2 records",
    )
    parsed = timings("\n".join(lines).encode("ascii"), attempts)
    require(
        canonical(parsed) == canonical(sample["timing"]),
        "NSTEP2 aggregate differs from records",
    )
    # Same 64-attempt rollover and event sampling in both shapes. This pure
    # reduction does not use the historical executable or its tile count.
    return bct.profile(parsed, attempts, elapsed)


def validate_sample(sample, mode, shape, experimental):
    rows, cols = shape
    per_attempt = rows * cols // 128
    launch = "experimental_direct_profile" if experimental else "compact_preset"
    source = shape if experimental else (1024, 1024)
    for field, value in (
        ("rows", rows),
        ("cols", cols),
        ("profile_rows", source[0]),
        ("profile_cols", source[1]),
        ("expected_tiles_per_attempt", per_attempt),
        ("configured_seconds", 6),
    ):
        require(bct.integer(sample[field], field) == value, f"unexpected {field}")
    require(
        sample["launch_path"] == launch
        and sample["shape_evidence"] == launch + "_and_exact_tile_counters"
        and sample["independent_shape_proof"] is False,
        "shape evidence",
    )

    elapsed = float(bct.number(sample["job_seconds"], "elapsed"))
    require(6 * 0.95 <= elapsed <= 12, "invalid elapsed time")
    attempts = bct.integer(sample["attempts"], "attempts", 1)
    tiles = bct.integer(sample["checked_tiles"], "checked tiles", 1)
    require(tiles == attempts * per_attempt, "tiles do not match attempts")
    work = tiles * MAC_PER_TILE / 1e12
    bct.same(sample["th_s"], work / elapsed, "wall TH/s")
    bct.same(sample["attempts_s"], attempts / elapsed, "attempts/s")
    bct.same(sample["configured_th_s"], work / 6, "configured TH/s")

    steady = sample["steady"]
    start, end = (float(bct.number(steady[k], k)) for k in ("start_s", "end_s"))
    require(
        bct.integer(steady["warmup_seconds"], "warmup") == 2
        and 2 <= start <= 2.25
        and 5.75 <= end < 6
        and end <= elapsed,
        "steady bounds",
    )
    seconds = end - start
    bct.same(steady["seconds"], seconds, "steady duration")
    points = bct.integer(steady["samples"], "progress points", 2)
    count = bct.integer(steady["attempts"], "steady attempts", 1)
    require(count <= attempts, "steady exceeds wall")
    ntiles = bct.integer(steady["checked_tiles"], "steady tiles", 1)
    require(ntiles == count * per_attempt, "steady tile count")
    speed = ntiles * MAC_PER_TILE / 1e12 / seconds
    bct.same(steady["th_s"], speed, "steady TH/s")
    result = {
        "attempts": attempts,
        "checked_tiles": tiles,
        "job_seconds": elapsed,
        "wall_th_s": work / elapsed,
        "steady": {
            "attempts": count,
            "seconds": seconds,
            "start_s": start,
            "end_s": end,
            "samples": points,
            "checked_tiles": ntiles,
            "th_s": speed,
        },
    }
    require(type(sample["rolling_samples"]) is list, "rolling samples")
    for item in sample["rolling_samples"]:
        require(
            isinstance(item["clock"], str)
            and re.fullmatch(r"[0-9]+:[0-9]+:[0-9]+", item["clock"]),
            "rolling clock",
        )
        bct.number(item["th_s"], "rolling TH/s")

    if mode == "B":
        require(
            "pipe_sequence" not in sample and "pipe_closed_at_exit" not in sample,
            "pipe on batch",
        )
    else:
        require(seconds <= 0.25 * (points - 1), "insufficient progress coverage")
        result["pipe_sequence"] = bct.integer(
            sample["pipe_sequence"], "pipe sequence", 2
        )
        require(type(sample["pipe_closed_at_exit"]) is bool, "pipe status")
        result["pipe_closed_at_exit"] = sample["pipe_closed_at_exit"]
    if mode == "T":
        result["nstep_after_attempt_warmup"] = profile(sample, attempts, elapsed)
    else:
        require(
            "timing" not in sample and "nstep_lines" not in sample, "unexpected NSTEP"
        )
    return result


def validate_report(report, mode, shape, experimental, expected_sha):
    require(report["executable_sha256"] == expected_sha, "unexpected build SHA")
    require(bct.integer(report["device"], "device") == 0, "declared device is not GPU0")
    require(report["pool_acceptance_checked"] is False, "unexpected pool measurement")
    samples = report["samples"]
    require(type(samples) is list and len(samples) == 1, "expected one sample")
    sample = samples[0]
    batch = mode == "B"
    for obj in (report, sample):
        require(
            type(obj) is dict
            and obj["batch"] is batch
            and obj["controlled"] is (not batch)
            and obj["pipe"] is (not batch)
            and obj["experimental_gb202geo1"] is experimental,
            "mode or experiment flag",
        )
    require(bct.integer(report["rows"], "rows") == shape[0], "top-level row count")
    # The original RATE1 schema has no worker record. Do not silently drop
    # a failed check, an orphan flag or a record from a different B/C/T run.
    requested = report.get("shape_report", False)
    require(type(requested) is bool, "invalid shape_report flag")
    if requested:
        expected = {
            "rows": shape[0],
            "cols": shape[1],
            "batch": batch,
            "controlled": not batch,
            "pipe": not batch,
            "timing": mode == "T",
        }
        require(
            experimental
            and sample.get("worker_shape_record_verified") is True
            and canonical(sample.get("worker_shape_record")) == canonical(expected),
            "missing or inconsistent NSHAPE1 evidence",
        )
    else:
        require(
            "worker_shape_record" not in sample
            and "worker_shape_record_verified" not in sample,
            "unexpected NSHAPE1 evidence",
        )
    result = validate_sample(sample, mode, shape, experimental)
    median = report["median_wall_th_s"]
    key = str(shape[1])
    require(type(median) is dict and set(median) == {key}, "wall median scope")
    bct.same(median[key], result["wall_th_s"], "wall median")
    return result


def load_side(paths, shape, experimental, expected_sha):
    require(len(paths) == len(MODES), "each side needs exactly six reports")
    reports, seen = [], set()
    for pos, (mode, path) in enumerate(zip(MODES, paths, strict=True), 1):
        try:
            raw = Path(path).read_bytes()
            report = json.loads(raw, object_pairs_hook=bct.unique_keys)
            canonical(report)
            item = validate_report(report, mode, shape, experimental, expected_sha)
            # Ignore paths, free-form metadata and rolling console text for identity.
            key = mode, canonical(item)
            require(key not in seen, "duplicate measurement")
            seen.add(key)
            # Recording configuration must not give an old run a new identity.
            if report.get("shape_report"):
                item["worker_shape_record_verified"] = True
                item["worker_shape_record"] = report["samples"][0][
                    "worker_shape_record"
                ]
            reports.append(
                dict(
                    position=pos,
                    sha256=hashlib.sha256(raw).hexdigest(),
                    mode=mode,
                    **item,
                )
            )
        except (
            KeyError,
            TypeError,
            IndexError,
            OverflowError,
            ValueError,
            OSError,
            RecursionError,
        ) as exc:
            reason = (
                str(exc)
                if isinstance(exc, (ValueError, KeyError))
                else "missing or invalid data"
            )
            raise RateError(f"{shape[1]} position {pos} ({mode}): {reason}") from exc
    return reports


def pair_metrics(baseline, candidate, index):
    first, second = baseline[index], candidate[index]
    return {
        "wall": {
            "baseline": first["wall_th_s"],
            "candidate": second["wall_th_s"],
            "on_off": ratio(second["wall_th_s"], first["wall_th_s"], "ON/OFF wall"),
        },
        "steady": {
            "baseline": first["steady"]["th_s"],
            "candidate": second["steady"]["th_s"],
            "on_off": ratio(
                second["steady"]["th_s"], first["steady"]["th_s"], "ON/OFF steady"
            ),
        },
    }


def relative_metrics(reports, numerator, denominator):
    return {
        "wall": ratio(
            reports[numerator]["wall_th_s"],
            reports[denominator]["wall_th_s"],
            "relative wall",
        ),
        "steady": ratio(
            reports[numerator]["steady"]["th_s"],
            reports[denominator]["steady"]["th_s"],
            "relative steady",
        ),
    }


def analyze(baseline_paths, candidate_paths, baseline_sha, candidate_sha):
    require(
        all(
            type(s) is str and HEX64.fullmatch(s) for s in (baseline_sha, candidate_sha)
        ),
        "expected SHA must be lowercase SHA-256",
    )
    require(
        baseline_sha != candidate_sha,
        "baseline and candidate must have different expected SHA",
    )
    baseline = load_side(baseline_paths, BASELINE, False, baseline_sha)
    candidate = load_side(candidate_paths, GEO1, True, candidate_sha)
    halves = []
    for half, offset in enumerate((0, 3)):
        positions = {baseline[i]["mode"]: i for i in range(offset, offset + 3)}
        b, c, t = (positions[m] for m in "BCT")
        halves.append(
            {
                "half": half,
                "order": MODES[offset : offset + 3],
                "C_over_B": {
                    "baseline": relative_metrics(baseline, c, b),
                    "candidate": relative_metrics(candidate, c, b),
                },
                "T_over_C": {
                    "baseline": relative_metrics(baseline, t, c),
                    "candidate": relative_metrics(candidate, t, c),
                },
                "ON_OFF": {
                    label: pair_metrics(baseline, candidate, index)
                    for index, label in ((b, "B"), (c, "C"), (t, "T"))
                },
            }
        )
    return {
        "schema": SCHEMA,
        "passed": True,
        "scope": {
            "sequence": "declared_B_C_T_T_C_B_not_observed",
            "metric": "nominal_checked_tile_mac_not_pool_work",
            "declared_device": "GPU0_not_independently_verified",
            "shape_evidence": "declared_profile_and_exact_tile_counters_not_independent_proof",
            "nstep_evidence": "saved_nstep2_records_match_aggregate",
            "chronology": "not_established",
            "pool_acceptance": False,
        },
        "work_per_attempt": {
            "unit": "tiles",
            "mac_per_tile": MAC_PER_TILE,
            "baseline": BASELINE[0] * BASELINE[1] // 128,
            "candidate": GEO1[0] * GEO1[1] // 128,
            "on_off": ratio(
                GEO1[0] * GEO1[1] // 128, BASELINE[0] * BASELINE[1] // 128, "work ratio"
            ),
        },
        "baseline": {
            "shape": list(BASELINE),
            "executable_sha256": baseline_sha,
            "reports": baseline,
        },
        "candidate": {
            "shape": list(GEO1),
            "executable_sha256": candidate_sha,
            "reports": candidate,
        },
        "halves": halves,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--baseline",
        nargs=6,
        required=True,
        type=Path,
        help="six OFF JSON reports in B C T T C B order",
    )
    parser.add_argument(
        "--candidate",
        nargs=6,
        required=True,
        type=Path,
        help="six ON JSON reports in B C T T C B order",
    )
    parser.add_argument("--baseline-sha", required=True)
    parser.add_argument("--candidate-sha", required=True)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    try:
        report = analyze(
            args.baseline, args.candidate, args.baseline_sha, args.candidate_sha
        )
    except RateError as error:
        report = {"schema": SCHEMA, "passed": False, "error": str(error)}
    encoded = json.dumps(report, indent=2, allow_nan=False) + "\n"
    if args.output:
        try:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            with args.output.open("x", encoding="utf-8") as target:
                target.write(encoded)
        except OSError as exc:
            print(f"cannot create output: {exc.strerror}", file=sys.stderr)
            return 1
    else:
        print(encoded, end="")
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
