"""Replay frozen Linux NIF1 wake measurements. No worker or system calls under test."""

import csv
import json
import math
import re
import statistics as stats
import sys
from pathlib import Path


def check_controls(archive, variant):
    checks = archive / "checks"
    assert (checks / f"{variant}-test.txt").read_bytes() == b"inference gate ok\n"
    data = (checks / f"{variant}-controls.txt").read_bytes()
    assert data.endswith(b"\n")
    rows = iter(data.decode("ascii").splitlines())
    for mode, status in enumerate((0, 1000, -1, -1, 0)):
        assert next(rows) == f"control {mode} {status}"
        last = 0
        for seq in (1, 3):
            fields = next(rows).split()
            if seq == 3 and status == -1:
                assert len(fields) == 3 and fields[:2] == ["NPIPE1", "CLOSED"]
                assert int(fields[2]) >= last
                continue
            tag, number, seen, a, s, d, ack = fields
            assert (tag, number, a, s, d) == ("NDRAIN1", str(seq), "0", "0", "0")
            assert last <= int(seen) <= int(ack)
            last = int(ack)
    assert next(rows, None) is None


def analyze(archive, target):
    # The replay uses assertions for structural and timing invariants.
    if not __debug__:
        raise RuntimeError("assertions required")
    raw = archive / "raw"
    pairs = range(4)
    ab = ("base", "wake")
    phases = (200, 800, 1400, 2000, 2600)
    trials, groups, quiet = [], [], []
    generations = set()
    orders = list(
        csv.DictReader((raw / "order.tsv").read_text().splitlines(), delimiter="\t")
    )
    expected = [
        (p, v, k)
        for p in pairs
        for k in ("cycle", "hold", "eof")
        for v in (ab if p in (0, 3) else ab[::-1])
    ]
    assert [(int(r["pair"]), r["variant"], r["kind"]) for r in orders] == expected
    prior_end = 0
    bounds = {}
    for r in orders:
        assert prior_end <= int(r["start_ns"]) < int(r["end_ns"])
        prior_end = int(r["end_ns"])
        bounds[int(r["pair"]), r["variant"], r["kind"]] = (
            int(r["start_ns"]),
            prior_end,
        )
        path = raw / "{pair}-{variant}-{kind}.txt".format(**r)
        assert path.is_file() and path.read_bytes().endswith(b"\n")

    def parse_group(pair, v):
        lines = iter((raw / f"{pair}-{v}-cycle.txt").read_text().splitlines())

        def take(tag):
            row = next(lines).split()
            assert row[0] == tag
            return row[1:]

        pp, gen, w, m, elapsed, cpu, vol, invol = take("group")
        assert re.fullmatch("[0-9a-f]{32}", gen) and gen not in generations
        generations.add(gen)
        assert (int(pp), int(w), int(m)) == (pair, 5, 50) and 0 < int(cpu) <= int(
            elapsed
        )
        groups.append(
            {
                "pair": pair,
                "variant": v,
                "generation": gen,
                "warm": int(w),
                "n": int(m),
                "wall_ns": int(elapsed),
                "cpu_ns": int(cpu),
                "voluntary": int(vol),
                "involuntary": int(invol),
            }
        )
        start, end = bounds[pair, v, "cycle"]
        prev_ts, prev_end = 0, start

        def publication(seq):
            nonlocal prev_ts, prev_end
            before, after, tag, stamp, sequence, duty, trim = take("write")
            assert tag == "NIF1" and (int(sequence), int(duty), int(trim)) == (
                seq,
                1000 if seq % 2 == 0 else 0,
                int(seq == 1),
            )
            assert (
                int(stamp) >= prev_ts
                and int(stamp) > 0
                and prev_end <= int(before) <= int(after) <= end
            )
            prev_ts, prev_end = int(stamp), int(after)
            return int(before), int(after)

        def hold(i, callback):
            before, after = publication(2 * i + 1)
            seq, seen, a, s, d, ack, tiles, g = take("NDRAIN2")
            assert g == gen and int(seq) == 2 * i + 1 and int(tiles) == 61440 * i
            assert (int(a), int(s), int(d)) == callback and int(d) <= before <= int(
                seen
            ) <= int(ack)
            return before, after, int(seen), int(ack)

        hb, he, seen, ack = hold(0, (0, 0, 0))
        prev = 0
        for i in range(55):
            before, after = publication(2 * i + 2)
            seq, done, admit, prior = map(int, take("NRESUME1"))
            assert (seq, prior) == (2 * i + 2, prev)
            (
                idx,
                phase,
                deadline,
                entered,
                exited,
                a0,
                a1,
                read,
                submit,
                finish,
                wcpu,
            ) = map(int, take("attempt"))
            assert (idx, phase) == (i, phases[(3 * (i % 5) + i // 5 + pair) % 5])
            assert ack + 1000 * phase <= before <= exited
            assert (
                hb
                <= deadline - 3_000_000
                <= seen
                <= ack
                <= entered
                <= exited
                <= a0
                <= admit
                <= a1
                <= submit
                <= finish
                == done
            )
            assert 0 <= read <= a1 - a0 and wcpu >= 0
            if i == 5:
                first_wait = entered
            rb, rend, rs, ra = hold(i + 1, (admit, submit, done))
            x = {
                "pair": pair,
                "variant": v,
                "generation": gen,
                "index": i,
                "warm": int(i < 5),
                "target_us": phase,
                "grant_seq": seq,
                "hold_before": hb,
                "hold_after": he,
                "seen": seen,
                "ack": ack,
                "poll_deadline": deadline,
                "wait_in": entered,
                "before": before,
                "after": after,
                "wait_out": exited,
                "admit_in": a0,
                "admitted": admit,
                "admit_out": a1,
                "read_ns": read,
                "submit": submit,
                "done": done,
                "prev_done": prior,
                "hold2_before": rb,
                "hold2_after": rend,
                "hold2_seen": rs,
                "hold2_ack": ra,
                "tiles": (i + 1) * 61440,
                "wait_cpu": wcpu,
                "phase_min": before - ack,
                "phase_max": after - ack,
                "late": before - ack - 1000 * phase,
                "write": after - before,
                "remaining": max(0, deadline - after),
                "over_poll": exited - deadline,
                "ack_to_exit": exited - ack,
                "admit_call": a1 - a0,
                "grid": done - submit,
                "post": done - exited,
                "ack_to_done": done - ack,
                "hold2_min": max(0, ra - rend),
                "hold2_max": ra - rb,
            }
            for tag, stamp in [("exit", exited), ("admit", admit), ("finish", done)]:
                x[tag + "_min"] = max(0, stamp - after)
                x[tag + "_max"] = stamp - before
            trials.append(x)
            prev = done
            hb, he, seen, ack = rb, rend, rs, ra
        assert ack <= end and next(lines, None) is None
        assert ack - first_wait <= int(elapsed) <= end - start

    def parse_quiet(path, eof, pair, v):
        lines = path.read_text().splitlines()
        assert len(lines) == 2 + eof and lines[0].startswith("quiet ")
        flag, begin, trigger, stop, end, cpu, vol, inv, status = map(
            int, lines[0].split()[1:]
        )
        assert (
            flag == eof
            and status == -eof
            and begin < trigger < stop <= end
            and 0 < cpu <= end - begin
        )
        tag, seq, seen, a, s, d, ack = lines[1].split()
        assert [tag, seq, a, s, d] == ["NDRAIN1", "1", "0", "0", "0"] and int(
            seen
        ) <= int(ack) <= begin
        if pair is not None:
            first, last = bounds[pair, v, "eof" if eof else "hold"]
            assert first <= int(seen) and end <= last
        closure = None
        if eof:
            assert lines[2].startswith("NPIPE1 CLOSED ")
            closure = int(lines[2].split()[2])
            assert trigger <= closure <= end
        return {
            "pair": pair,
            "variant": v,
            "kind": "eof" if eof else "hold",
            "wall_ns": end - begin,
            "cpu_ns": cpu,
            "voluntary": vol,
            "involuntary": inv,
            "stop_ns": end - stop,
            "closure_ns": closure - trigger if eof else None,
        }

    for p in pairs:
        for v in ab:
            parse_group(p, v)
            for f, k in enumerate(("hold", "eof")):
                quiet.append(parse_quiet(raw / f"{p}-{v}-{k}.txt", f, p, v))
    for v in ab:
        check_controls(archive, v)
    assert len(trials) == 440
    parse_quiet((archive / "checks/eof-instrumented.txt"), 1, None, "wake")
    trace = (archive / "checks/eof-syscalls.txt").read_text().splitlines()
    [hup] = [i for i, line in enumerate(trace) if "POLLHUP" in line]
    pid = trace[hup].split()[0]
    later = [s for s in trace[hup + 1 :] if s.startswith(pid + " ")]
    assert all("ppoll" not in s for s in later)
    sleeps = sum("clock_nanosleep(" in line for line in later)
    assert sleeps >= 1 and later[-1].endswith("exited with 0 +++")

    def write(name, rows):
        with (target / f"{name}.csv").open("x", newline="") as out:
            writer = csv.DictWriter(out, fieldnames=rows[0].keys(), lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)

    def distribution(xs):
        a = sorted(xs)
        return {
            "p50": stats.median(a),
            "p95": a[math.ceil(0.95 * len(a)) - 1],
            "mean": stats.mean(a),
            "min": a[0],
            "max": a[-1],
        }

    def summarize(rows, fields):
        return {f: distribution([r[f] for r in rows]) for f in fields.split()}

    def valid(r):
        return r["wait_in"] <= r["before"] and r["after"] < r["poll_deadline"]

    def describe(rows):
        a = summarize(
            rows,
            "phase_min phase_max late write remaining over_poll ack_to_exit exit_min exit_max admit_min admit_max admit_call read_ns grid post finish_min finish_max ack_to_done wait_cpu hold2_min hold2_max",
        )
        a.update(
            n=len(rows),
            start_early=sum(r["before"] < r["wait_in"] for r in rows),
            overrun=sum(r["after"] >= r["poll_deadline"] for r in rows),
            exit_inside_write=sum(r["wait_out"] < r["after"] for r in rows),
            exit_before_poll=sum(r["over_poll"] < 0 for r in rows),
        )
        return a

    stats_out = {"after_hup_sleeps": sleeps}
    for v in ab:
        g = [x for x in groups if x["variant"] == v]
        rows = [r for r in trials if r["variant"] == v and not r["warm"]]
        assert len(rows) == 200
        s = {"all": describe(rows), "valid": describe([r for r in rows if valid(r)])}
        for phase in phases:
            sel = [r for r in rows if r["target_us"] == phase]
            assert len(sel) == 40
            s[str(phase)] = describe(sel)
        s["cpu_ns_cycle"] = sum(r["cpu_ns"] for r in g) / len(rows)
        s["wall_ns_cycle"] = sum(r["wall_ns"] for r in g) / len(rows)
        for k in ("hold", "eof"):
            q = [r for r in quiet if r["variant"] == v and r["kind"] == k]
            s[k] = summarize(
                q,
                "wall_ns cpu_ns voluntary involuntary stop_ns"
                + (" closure_ns" if k == "eof" else ""),
            )
            s[k]["cpu_ms_per_s"] = (
                1000 * sum(r["cpu_ns"] for r in q) / sum(r["wall_ns"] for r in q)
            )
        stats_out[v] = s
    by = {(r["pair"], r["index"], r["variant"]): r for r in trials if not r["warm"]}
    deltas = []
    for p in pairs:
        for i in range(5, 55):
            b, w = (by[p, i, v] for v in ab)
            assert b["target_us"] == w["target_us"]
            d = {
                "pair": p,
                "index": i,
                "target_us": b["target_us"],
                "both_valid": int(valid(b) and valid(w)),
            }
            for k in ("exit", "admit", "finish"):
                d[k + "_low"] = b[k + "_min"] - w[k + "_max"]
                d[k + "_high"] = b[k + "_max"] - w[k + "_min"]
                d[k + "_after"] = b[k + "_min"] - w[k + "_min"]
            d.update(
                from_ack=b["ack_to_done"] - w["ack_to_done"],
                phase_delta=b["phase_max"] - w["phase_max"],
            )
            deltas.append(d)

    def differences(rows):
        return dict(
            n=len(rows),
            strictly_earlier=sum(d["exit_low"] > 0 for d in rows),
            **summarize(
                rows,
                "exit_low exit_high exit_after admit_low admit_high admit_after finish_low finish_high finish_after from_ack phase_delta",
            ),
        )

    stats_out["paired"] = {
        "all": differences(deltas),
        "valid": differences([r for r in deltas if r["both_valid"]]),
        "groups": [differences([r for r in deltas if r["pair"] == p]) for p in pairs],
    }
    for phase in phases:
        stats_out["paired"][str(phase)] = differences(
            [r for r in deltas if r["target_us"] == phase]
        )
    impact = {}
    for v in ab:
        impact[v + "_cpu_ms_per_s"] = (
            1000 * stats_out[v]["cpu_ns_cycle"] / stats_out[v]["wall_ns_cycle"]
        )
    impact["completion_definitely_earlier"] = sum(d["finish_low"] > 0 for d in deltas)
    impact["completion_definitely_later"] = sum(d["finish_high"] < 0 for d in deltas)
    impact["count_slower_from_ack"] = sum(d["from_ack"] < 0 for d in deltas)
    impact["slow_from_ack_by_target_us"] = {
        str(phase): sum(d["target_us"] == phase and d["from_ack"] < 0 for d in deltas)
        for phase in phases
    }
    impact["worst_delta_from_ack_ns"] = min(d["from_ack"] for d in deltas)
    hold_pairs = [
        (by[p, i, "base"], by[p, i, "wake"]) for p in pairs for i in range(5, 55)
    ]
    impact["hold_slower_after_write"] = sum(
        b["hold2_min"] < w["hold2_min"] for b, w in hold_pairs
    )
    impact["hold_definitely_slower"] = sum(
        b["hold2_max"] < w["hold2_min"] for b, w in hold_pairs
    )
    target.mkdir(mode=0o700)
    (target / "impact.json").write_text(
        json.dumps(impact, indent=2, sort_keys=True) + "\n"
    )
    for name, rows in [
        ("trials", trials),
        ("groups", groups),
        ("quiet", quiet),
        ("pairs", deltas),
    ]:
        write(name, rows)
    with (target / "summary.json").open("x") as out:
        print(
            json.dumps(stats_out, indent=2, sort_keys=True, allow_nan=False), file=out
        )
    return stats_out, impact


if __name__ == "__main__":
    analyze(Path(sys.argv[1]), Path(sys.argv[2]))
    print(
        "Verified 440 callbacks, 448 ACKs, 200 measured pairs, 16 quiet controls and EOF trace."
    )
