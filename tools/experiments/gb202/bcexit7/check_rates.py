"""Reproduce the BCEXIT7 report reader offline from its original Git revision."""

import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import types
from unittest.mock import patch

TOOLS = Path(__file__).resolve().parents[3]
SOURCE = TOOLS / "experiments/gb202/rates.py"
PROFILE = TOOLS / "attempt_profile.py"
REV = "37d50c4eda64e85f562f488a49317fd06273002e"
EXPECTED = "56625512b11469159b08525b146daa76a121cfaa0f79e8a3faa92669dc30160b"
OLD = "ef5c7ddaecd6c14ce4a010169d761cd7eb58680ed315bad6463efc31e1f95a95"
NEW = "0bcaa752eae5c011088b3fba0a8076b626ce903f1801bd4e6f81ca73439fd69c"
ORIGIN = "bd39df788573bbfb003b564d496496121b44ea7ca5d3126b407eaf9e5343e84c"
AUX = "0b9ffb877f6f641e45002967142f39b8087635aaf3b76fd199ed30c4c2240a75"


def verified(data, expected):
    if hashlib.sha256(data).hexdigest() != expected:
        raise ValueError(f"expected SHA-256 {expected}")
    return data


def build():
    # Keep the original parser frozen, including when the main reader evolves.
    ref = f"{REV}:{SOURCE.relative_to(TOOLS.parent).as_posix()}"
    base = subprocess.check_output(
        ["git", "-C", str(TOOLS.parent), "cat-file", "blob", ref]
    )
    verified(base, ORIGIN)
    anchor = f'KIT = "{OLD}"\n'.encode()
    if base.count(anchor) != 1 or base.count(OLD.encode()) != 1 or NEW.encode() in base:
        raise ValueError("ambiguous executable identity")
    candidate = base.replace(anchor, f'KIT = "{NEW}"\n'.encode(), 1)
    return base, verified(candidate, EXPECTED)


def load(name, path, data):
    mod = types.ModuleType(name)
    mod.__file__ = str(path)
    exec(compile(data, str(path), "exec"), mod.__dict__)
    return mod


def sample(mode, digest):
    # Synthetic accounting only. No job files or issued work.
    def row(attempts, seconds):
        return dict(
            attempts=attempts,
            checked_tiles=attempts * 61440,
            th_s=attempts * 32212254720 / 1e12 / seconds,
        )

    flags = dict(rows=1536, batch=mode == "B", controlled=mode == "C", pipe=mode == "C")
    steady = dict(
        row(64, 3.75),
        warmup_seconds=2,
        seconds=3.75,
        start_s=2.125,
        end_s=5.875,
        samples=16,
    )
    full = dict(
        row(128, 6),
        **flags,
        steady=steady,
        cols=5120,
        configured_seconds=6,
        job_seconds=6,
        attempts_s=128 / 6,
    )
    full["configured_th_s"] = full["th_s"]
    if mode == "C":
        full.update(pipe_sequence=9, pipe_closed_at_exit=False)
    return dict(
        flags,
        executable_sha256=digest,
        pool_acceptance_checked=False,
        device=0,
        samples=[full],
        median_wall_th_s={"5120": full["th_s"]},
    )


def pair(mod, b, c):
    rows = []
    for mode, digest in zip("BC", (b, c), strict=True):
        raw = json.dumps(sample(mode, digest), allow_nan=False)
        rows.append(
            mod.sample(json.loads(raw, object_pairs_hook=mod.unique_keys), mode)
        )
    return rows


def check(base, candidate):
    profile = verified(PROFILE.read_bytes(), AUX)
    with patch.object(sys, "path", sys.path.copy()), patch.dict(sys.modules):
        sys.modules["attempt_profile"] = load("attempt_profile", PROFILE, profile)
        original = load("original_rates", SOURCE, base)
        revised = load("candidate_rates", SOURCE, candidate)
        if pair(original, OLD, OLD) != pair(revised, NEW, NEW):
            raise AssertionError("accounting changed")
        unknown = "0" * 64
        for b, c in (
            (OLD, OLD),
            (NEW, OLD),
            (OLD, NEW),
            (unknown, NEW),
            (NEW, unknown),
        ):
            try:
                pair(revised, b, c)
            except ValueError as exc:
                if str(exc) != "KIT or pool":
                    raise
            else:
                raise AssertionError("unbound pair accepted")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--emit", action="store_true", help="write the verified reader to stdout"
    )
    args = parser.parse_args()
    baseline, reader = build()
    check(baseline, reader)
    if args.emit:
        sys.stdout.buffer.write(reader)
    else:
        print("Synthetic B/C only. Counters identical. Five mismatched pairs rejected.")
        print("Reader SHA-256", EXPECTED)
