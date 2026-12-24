# SPDX-License-Identifier: MIT
"""Validate closed pairs locally. Only relative durations and fractions leave compare()."""
import ast
from hashlib import sha256
import json
from pathlib import Path
import sys

if __package__:
    from .joint import joint
    from .silence import extract, require
    from .split_stall import split
else:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from joint import joint
    from silence import extract, require
    from split_stall import split


THRESHOLD_NS = 100_000_000  # The same descriptive threshold as silence.extract.


def _read(root, name):
    return json.loads((root / (name + ".json")).read_bytes())


def _clock(client, launcher):
    # Inspect source as data. Each child uses the default BOOTTIME clock,
    # without subtracting its own request start.
    functions = {n.name: n for n in ast.parse(client).body if isinstance(n, ast.FunctionDef)}
    now, = functions["_boot_ns"].body
    require(isinstance(now, ast.Return)
            and ast.unparse(now.value) == "time.clock_gettime_ns(time.CLOCK_BOOTTIME)")
    args = functions["exchange"].args
    defaults = dict(zip((arg.arg for arg in args.kwonlyargs), args.kw_defaults))
    require(ast.unparse(defaults["clock"]) == "_boot_ns")
    call, = (n for n in ast.walk(ast.parse(launcher)) if isinstance(n, ast.Call)
             and ast.unparse(n.func) == "client.exchange")
    require(all(k.arg and k.arg != "clock" for k in call.keywords))


def _window(root, leg, *, match_cache=False):
    closed = _read(root, "closed")
    m = _read(root, "measurements")
    cert = (root / "success-evidence.json").read_bytes()
    require(m == json.loads(cert) and closed["proof"] == sha256(cert).hexdigest())
    require(m["leg"] == closed["leg"] == leg and m["comparison_eligible"]
            and closed["comparison_eligible"] and closed["slot_released"]
            and m["accounting"]["control_delivered"] == m["confirmed_exits"] == 2)
    require(m["mode"] == "parallel" and m["parallel"]["client"]["peak"] == 2
            and m["parallel"]["content_overlap_observed"] and not m["cache"]["conflict"]
            and m["cache"]["complete"] and m["hardware_trial"] == (leg == "B"))
    if match_cache:
        cache = m["cache"]["cached_tokens"]
        individual = extract(root, expected_cache=cache)
    else:
        individual = extract(root)
    manifest = (root / "preserved.sha256").read_bytes()
    require(sha256(manifest).hexdigest() == m["inventory"])
    entries = [line.split("  ", 1) for line in manifest.decode().splitlines()]
    pins = {name: digest for digest, name in entries}
    require(len(entries) == len(pins))

    def verified(name):
        key = "preserved/" + name
        data = (root / key).read_bytes()
        require(sha256(data).hexdigest() == pins[key])
        return data

    clock_files = verified("client.py"), verified("one.py")
    _clock(*clock_files)
    reports = [json.loads(verified(f"client-{i}-exited.json"))["report"] for i in (1, 2)]
    if match_cache:
        for counts in (m["cache"]["usage"], [c["cached_tokens"] for c in m["clients"]],
                       [r["cached_tokens"] for r in reports]):
            require(counts == cache and all(type(v) is int for v in counts))
    plan = json.loads(verified("spent.json"))["clients"]
    first = min(report["start_ns"] for report in reports)
    common = m["parallel"]
    for r, client, planned, marks in zip(reports, m["clients"], plan, common["marks_ns"], strict=True):
        require(r["rid"] == client["rid"] == planned["rid"] and r["answer_correct"]
                and r["body_sha256"] == planned["body_sha256"])
        require(marks == {name: r[name + "_ns"] - first for name in
                          ("start", "body", "content_first", "content_last", "eof", "finish")})
    times = [r["chunk_ns"] for r in reports]
    require(min(t[-1] for t in times) - max(t[0] for t in times) == common["content"]["overlap_ns"])
    reports.sort(key=lambda r: r["body_ns"])
    return m, reports, individual, clock_files


def _summary(reports, individual):
    first, second = [r["chunk_ns"] for r in reports]
    durations = joint(first, second, THRESHOLD_NS)
    require(durations is not None)
    overlap = durations["overlap_ns"]
    long_end = first[individual[0]["after_event"]]
    # silence.extract verifies second[0] == content_first_ns on the same clock.
    before, middle, after = split(first, THRESHOLD_NS, reports[1]["body_ns"], second[0])
    require(before + middle + after == individual[0]["excess_ns"])
    return dict(**durations, both_fraction=durations["both_ns"] / overlap,
                either_fraction=durations["either_ns"] / overlap,
                first_span_ns=first[-1] - first[0], second_span_ns=second[-1] - second[0],
                first_full_excess_ns=individual[0]["excess_ns"],
                excess_before_second_body_ns=before,
                excess_second_body_to_first_text_ns=middle,
                excess_after_second_first_text_ns=after,
                second_full_excess_ns=individual[1]["excess_ns"],
                first_full_fraction=individual[0]["fraction"],
                second_full_fraction=individual[1]["fraction"],
                body_gap_ns=reports[1]["body_ns"] - reports[0]["body_ns"],
                second_start_minus_first_longest_end_ns=second[0] - long_end)


def paired_reports(root, *, reverse=False):
    """Return private reports and silence rows in A/B order, each sorted by body time."""
    require(type(reverse) is bool)
    root = Path(root)
    a, b = (root / "a43", root / "b49") if reverse else (root / "a42", root / "b48")
    ma, ra, ia, clocks_a = _window(a, "A", match_cache=reverse)
    mb, rb, ib, clocks_b = _window(b, "B", match_cache=reverse)
    require(clocks_a == clocks_b and ma["checks"] == mb["checks"])
    if reverse:
        # The session checks plan order. Analysis compares body order, which can differ.
        require(ma["cache"]["cached_tokens"] == mb["cache"]["cached_tokens"])
        require([r["cached_tokens"] for r in ra] == [r["cached_tokens"] for r in rb])
    # The second window owns the link and comparison. Its A and B keys still
    # identify the respective legs, even when the worker ran first.
    (first, m1), (second, m2) = ((b, mb), (a, ma)) if reverse else ((a, ma), (b, mb))
    require(m1["pair_ref"] is m1["pair_proof"] is None and m2["pair_ref"] == first.name
            and m2["pair_proof"] == _read(first, "closed")["proof"])
    require(_read(second, "link") == dict(reference=first.name, proof=m2["pair_proof"]))
    require(m1["finish_ns"] < m2["start_ns"] and ma["authority"] == mb["authority"]
            and ma["generation"] != mb["generation"] and ma["operation"] != mb["operation"])
    pair = _read(second, "comparison")
    require(pair["order"] == m1["leg"] + m2["leg"] and pair["delta"] == "B minus A"
            and pair["comparable"] is True and pair["content_overlap_both"] is True
            and pair["A"] == ma["operation"] and pair["B"] == mb["operation"])
    for key in ("authority", "cache", "hardware", "operation", "order", "parallel",
                "signatures", "success", "unique_clients"):
        require(pair["checks"][key] is True)
    require(len({r["rid"] for r in ra + rb}) == 4)
    for key in ("profile_sha256", "content_sha256"):
        require(len({r[key] for r in ra + rb}) == 1)
    return (ra, ia), (rb, ib)


def compare(root):
    (ra, ia), (rb, ib) = paired_reports(root)
    return {"A42": _summary(ra, ia), "B48": _summary(rb, ib)}


if __name__ == "__main__":
    try:
        directory, = sys.argv[1:]
        print(json.dumps(compare(directory), sort_keys=True, allow_nan=False))
    except (OSError, ValueError, TypeError, KeyError, SyntaxError, AttributeError, IndexError):
        raise SystemExit("Missing or inconsistent pair evidence") from None
