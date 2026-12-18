"""Audit gaps between sequential waves using one monotonic clock, offline."""
import argparse
import json
from pathlib import Path
from statistics import median


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def stamp(value):
    require(type(value) is int and value >= 0, "missing or invalid monotonic timestamp")
    return value


def gaps(doc, delays_ms):
    """Match the explicit delay schedule to the received order of complete waves.

    Concurrent clients have no confirmed individual mapping to accepts. Compare
    the final DONE of the prior wave to the earliest start and earliest accept
    of the next wave. Never use these observations as a CUDA drain signal.
    """
    waves = doc["waves"]
    require(doc["error"] is None and len(waves) == len(delays_ms) + 1, "incomplete run")
    require(doc["admission"] == [e for w in waves for e in w["accept"]], "admission mismatch")
    previous = None
    samples = []
    for wave in waves:
        rows = wave["rows"]
        count = len(rows)
        require(count and count == len(wave["accept"]), "wrong connection count")
        require(wave["counts"]["request_success_total"] == count and
                wave["counts"]["num_preemptions_total"] == 0, "failed or preempted wave")
        begin, end = stamp(wave["a"]), stamp(wave["z"])
        for row in rows:
            require(row["ok"] and row["http_status"] == 200 and
                    begin <= stamp(row["t0_ns"]) <= stamp(row["content_first_ns"]) <=
                    stamp(row["done_ns"]) <= end, "invalid response timing")
        starts = [stamp(r["t0_ns"]) for r in rows]
        last = max(stamp(r["done_ns"]) for r in rows)
        accepts = [stamp(e[0]) for e in wave["accept"]]
        require(min(starts) <= min(accepts) <= max(accepts) <= last, "accept outside wave")
        if previous is not None:
            require(previous <= begin, "overlapping waves")
            samples.append(((min(starts) - previous) / 1e6, (min(accepts) - previous) / 1e6))
        previous = last
    result = []
    for delay in sorted(set(delays_ms)):
        selected = [s for s, d in zip(samples, delays_ms) if d == delay]
        summary = dict(delay_ms=delay, count=len(selected))
        for name, values in zip(("to_client_ms", "to_accept_ms"), zip(*selected)):
            summary[name] = dict(min=min(values), median=median(values), max=max(values),
                                 total=sum(values))
        result.append(summary)
    return result


def cycle1(short, mixed):
    expected = [f"short{n}r{i}-{phase}" for i in range(5)
                for n in ((1, 2) if i % 2 == 0 else (2, 1)) for phase in ("cold", "warm")]
    for doc, labels in ((short, expected), (mixed, ["mix-cold", "mix-warm"])):
        require([w["label"] for w in doc["waves"]] == labels, "unexpected wave order")
        for wave in doc["waves"]:
            n = int(wave["label"][5]) if doc is short else 2
            require(len(wave["rows"]) == n and wave["warm"] == wave["label"].endswith("-warm"),
                    "wrong wave shape or cache mode")
    return dict(short=gaps(short, [17000] * 2 + [120] * 17), mixed=gaps(mixed, [250]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("short", type=Path)
    parser.add_argument("mixed", type=Path)
    args = parser.parse_args()
    print(json.dumps(cycle1(json.loads(args.short.read_bytes()), json.loads(args.mixed.read_bytes())),
                     indent=2, allow_nan=False))
