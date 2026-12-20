"""Static check of eight named AUTH2 guest transcripts. No hardware control."""
import argparse
import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import review


# Profile order, observed offset and SHA-256 of exact console bytes.
EXPECTED = {
    1209: ("fresh", 24000036, "74858292b787c09aa01bd6e976d682f55a0c1553bb0daf0cf59cd108832a083c"),
    1210: ("clean", 24000032, "b263e1808d11f18018297c365baa40589c1d354c00dc3856c40877a3f1f471de"),
    1211: ("loss", 24000027, "811a67c0c0b824c6739af14d0af0b48d1cd529e1c491c4ec8015c4ed18caad2e"),
    1212: ("stall", 24000029, "b5855cb5aab7357b7811896d50e1aa3a836b91e581ec92f0425663c0865c8a10"),
    1213: ("clean", 24000038, "26afb783536189c1593409944f78864cf1904de870e6466c3dd3b4342c1380e0"),
    1214: ("fresh", 24000028, "72246d80b065da5225a3446ea5b5c0f1642f4e92939950460f5c5bee8fde8b7a"),
    1215: ("loss", 24000056, "cc2cef3c42de012a185ccb9558632709f42e39c6675b29ffa6fcef9fd2406421"),
    1216: ("stall", 24001232, "f11da7f0e35d39b045a7e8902c3a6f861f9035b47d24dfa27d992ffb059a7cae"),
}


def profile(unit):
    return "fast" if unit < 1213 else "zero"


def read_logs(root):
    return {i: (root / ("lab" + profile(i)) / "logs" / f"units{i}.log").read_bytes()
            for i in EXPECTED}


def aggregate(logs):
    review.require(logs.keys() == EXPECTED.keys(), "unit set")
    reports = []
    for unit, (case, offset, digest) in EXPECTED.items():
        data = logs[unit]
        review.require(hashlib.sha256(data).hexdigest() == digest, f"units{unit} SHA-256")
        row = review.verify(data, auth2=profile(unit))
        review.require((row["case"], row["offset_us"]) == (case, offset), "identity")
        review.require(row["accepted"] == (case != "stall" and unit != 1210), "outcome")
        if case == "clean":
            review.require(row["residual_freq_scaled"] == (16653 if unit == 1210 else 0),
                           "clean residual")
        reports.append(dict(unit=unit, **row))
    return dict(guests=reports, ttl_ns=review.TTL,
                reset_count=sum(r["observed_resets"] for r in reports),
                timely_resets=[r["unit"] for r in reports if r["observed_resets"] and r["accepted"]],
                late_resets=[r["unit"] for r in reports if r["observed_resets"] and not r["accepted"]],
                rejected_clean=[r["unit"] for r in reports if r["case"] == "clean" and not r["accepted"]],
                exact_clean=[r["unit"] for r in reports if r["case"] == "clean" and r["accepted"]],
                fixture_mismatch=[r["unit"] for r in reports if not r["offset_matches_24s_fixture"]],
                live_qualified=False, gpu=False)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("root", type=Path)
    try:
        result = aggregate(read_logs(cli.parse_args().root))
    except (OSError, ValueError) as error:
        cli.error(str(error))
    print(json.dumps(result, indent=2, allow_nan=False))
