"""In-memory checks on two isolated logs. No new guest runs or file writes."""

import hashlib
import json
import re
import runpy
from functools import partial
from pathlib import Path

review = runpy.run_path(str(Path(__file__).with_name("review.py")))
verify, require, TTL = (review[k] for k in ("verify", "require", "TTL"))


def change(data, field, value):
    field = field.encode() + b"="
    out, n = re.subn(rb"\b" + field + rb"-?\d+", field + str(value).encode(), data, count=1)
    require(n and out != data, "mutation not applied")
    return out


def replace_reads(data, values):
    line = f"READS n={len(values)} stamps=" + ",".join(map(str, values))
    return re.sub(rb"READS [^\r\n]*", line.encode(), data, count=1)


def reject(data, check=None):
    try:
        (check or verify)(data)
    except ValueError:
        return
    raise RuntimeError("mutation accepted")


def with_rate(data, freq):
    head = rb"(RATE rc=5 tick=100(?:19|20) freq=)"
    return re.sub(head + rb"-?\d+", rb"\g<1>" + str(freq).encode(), data)


def with_samples(data, freq, names=("FIRST", "AFTER_EXIT")):
    tick = 10019 if b"PROBE FIRST tick=10019 " in data else 10020
    scaled = 124518400 if tick == 10019 else 131072000
    for name in names:
        prefix = f"PROBE {name} tick={tick} ".encode()
        fields = f"freq_scaled={freq} net_scaled={scaled + freq}".encode()
        data = re.sub(prefix + rb"freq_scaled=-?\d+ net_scaled=\d+", prefix + fields, data)
    return data


def damaged(data, report):
    first, deadline = report["first_ns"], report["deadline_ns"]
    ok = report["accepted"]
    reads = report["read_stops_ns"]
    if "offset_us" in report:
        for old, new in (
            (b"System clock wrong by ", b"Wrong offset "),
            (b"System clock wrong by ", b"System clock wrong by -"),
            (b"SYNC orphan b false", b"SYNC orphan b true"),
        ):
            yield data.replace(old, new, 1)
        for field in (b"state=0", b"flags=0x0", b"net_scaled=1"):
            pattern = rb"(PROBE FIRST [^\r\n]*)" + field.split(b"=")[0] + rb"=\S+"
            yield re.sub(pattern, rb"\g<1>" + field, data)
        outside = 131073 if report["reserve_profile"] else 1
        for freq in (outside, -outside):
            yield with_rate(data, freq)
            yield with_samples(data, freq)
        if report["reserve_profile"]:
            different = -1 if report["residual_freq_scaled"] != -1 else 0
            yield with_samples(data, different, ("AFTER_EXIT",))
        yield re.sub(rb"System clock wrong by \d+\.\d+", b"System clock wrong by 24.000500", data)
        for name in (b"FIRST", b"AFTER_EXIT", b"IMMEDIATE", b"AFTER_RETURN"):
            pattern = rb"(PROBE " + name + rb" [^\r\n]*maxerror_us=)16000000"
            yield re.sub(pattern, rb"\g<1>15999999", data)
    yield data + data
    yield data.split(b"FINAL elapsed")[0]
    for old, new in (
        (b"RUN audit", b"RUN restore"),
        (b"RUN audit", b"RUN audit\nRUN audit"),
        (b"SYNC after b false", b"SYNC after b true"),
        (b"SYNC later b false", b"SYNC later b true"),
        (b"flags=0x40", b"flags=0x2040"),
        (b"modes=0x5016", b"modes=0x6016"),
        (b"masked=6", b"masked=5"),
        (b"BOUND5_END rc=0", b"BOUND5_END rc=2"),
        (b"READS n=15", b"READS n=14"),
        (b"stamps=", b"stamps=,"),
    ):
        yield data.replace(old, new, 1)
    for field, value in {
        "first": first + 1, "deadline": deadline + 1, "received": first - 1,
        "frames": 1, "eof": 0, "spent": 0, "exact_args": 0, "syscall_exit": 0,
        "effects_seen": 2, "dispatch": deadline, "effect_exit": deadline,
        "writer_rc": 137 if ok else 0, "full_ns": 1, "reaped": first,
        "blocked": int(ok), "expired": int(ok), "cutoff": deadline - 1,
        "accepted": int(not ok), "audit_writes": 1, "gpu": 1, "utc": 1,
        "old_verified": 1, "stamp_span_ns": 500000, "elapsed_after_kill_ns": 10**10,
        "child": 1, "channel": 0, "wall_step_s": 3, "inner": deadline,
        "fourth": deadline, "delivered": deadline, "read_done": deadline + TTL,
        "age_ns": TTL, "margin_ns": 0, "decision": deadline, "phase": 1,
        "queue_us": 1, "maxerror_us": 15999999, "cancel": 1, "safe": 0,
        "wall_minus_mono_ns": 3000000, "boot_minus_mono_ns": -1000000,
        "mono_minus_raw_ns": 10**10, "delta_ns": TTL, "rate_write": 2,
    }.items():
        yield change(data, field, value)
    if not ok:
        yield change(data, "retry", 1)
    for n in range(15):
        yield replace_reads(data, reads[:n])
    for n in range(1, 15):
        changed = reads.copy()
        changed[n] = reads[n - 1]
        yield replace_reads(data, changed)
    rel = report["from_first_ns"]
    for i, t in (
        (0, report["process_start_ns"]), (2, first), (3, first),
        (8, first + rel["dispatch"]), (9, first + rel["effect_exit"]),
        (14, first + rel["fourth"]),
    ):
        changed = reads.copy()
        changed[i] = t
        yield replace_reads(data, changed)


def expired(fresh, stall):
    # All following examples are synthetic. Borrow two audit records only.
    audits = stall[stall.index(b"RUN audit"):stall.index(b"SYNC after")]
    late = fresh.replace(b"SYNC after", audits + b"SYNC after", 1)
    late = late.replace(b"BOUND5_END rc=0", b"BOUND5_END rc=2", 1)
    late = change(late, "accepted", 0)
    deadline = verify(fresh)["deadline_ns"]
    for offset in (0, 1):
        timed = change(late, "decision", deadline + offset)
        timed = change(timed, "age_ns", TTL + offset)
        timed = change(timed, "margin_ns", -offset)
        report = verify(timed)
        require(not report["accepted"] and report["result"] == "expired_external_decision",
                "expired decision")
        # A self-consistent timestamp can never authorize a late acceptance.
        claimed = change(fresh, "decision", deadline + offset)
        claimed = change(claimed, "age_ns", TTL + offset)
        reject(change(claimed, "margin_ns", -offset))

    interrupted = stall.replace(b"CASE stall", b"CASE fresh").replace(b"RUN stall", b"RUN restore")
    interrupted = interrupted[:interrupted.index(b"PROBE FIRST")] + interrupted[interrupted.index(b"BOUND channel"):]
    interrupted = interrupted.replace(b"BOUND5_END rc=0", b"BOUND5_END rc=2", 1)
    for field, value in (("frames", 1), ("fourth", 0), ("inner", 0), ("delivered", 0)):
        interrupted = change(interrupted, field, value)
    reads = verify(stall)["read_stops_ns"]
    for i in range(16):
        sample = replace_reads(interrupted, reads[:i])
        if i < 9:
            reject(sample)
        else:
            report = verify(sample)
            require(report["result"] == "incomplete_before_deadline" and not report["accepted"],
                    "interrupted decision")


if __name__ == "__main__":
    args = review["arguments"](tests=True)
    logs = [p.read_bytes() for p in args.logs]
    profile = dict(long_offset=args.long_offset, reserve=args.reserve)
    verify = partial(review["verify"], **profile)
    other_profile = partial(review["verify"], long_offset=not args.long_offset)
    reports = [verify(logs[0])] if args.single else review["pair"](logs, **profile)
    for report in reports:
        require(report["accepted"] == (report["case"] == "fresh"), "expected reference outcome")
    counts = {}
    for data, report in zip(logs, reports):
        reject(data, other_profile)
        if args.reserve:
            for freq in (-131072, 131072):
                variant = with_rate(with_samples(data, freq), -freq)
                require(verify(variant)["residual_freq_scaled"] == freq, "reserve endpoint")
                reject(variant, partial(review["verify"], long_offset=True))
        errors = list(damaged(data, report))
        for mistake in errors:
            require(data != mistake, "mutation not applied")
            reject(mistake)
        counts[report["case"]] = len(errors)
    output = {"rejected": counts, "other_profile_rejected": len(logs)}
    if not args.single:
        expired(*logs)
        output.update(synthetic_expiry_offsets_ns=[0, 1], synthetic_interrupted_prefixes_checked=16)
    for path in args.reject_log:
        failed = path.read_bytes()
        for long, reserve in ((False, False), (True, False), (True, True)):
            reject(failed, partial(review["verify"], long_offset=long, reserve=reserve))
        output.setdefault("rejected_log_sha256", []).append(hashlib.sha256(failed).hexdigest())
    print(json.dumps(output))
