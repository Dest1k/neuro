"""Офлайн-проверка закрытого артефакта GEOMETRY1. Вывод только обезличенный."""
import base64
import collections
import datetime
import hashlib
import itertools
import json
import pathlib
import statistics
import sys

SHA = "2190821f96460f9ea1fd1e55fb0e87dec7f17361d1e7c1f948f0386519e7e838"
MSK = datetime.timezone(datetime.timedelta(hours=3))


def check(ok):
    if not ok:
        raise ValueError("Нарушена целостность или структура GEOMETRY1")


def load(data):
    check(hashlib.sha256(data).hexdigest() == SHA)
    proof = json.loads(data)
    files = proof["files"]
    check(set(files) == {"-probe.stdout", "-probe.stderr", ".nv", ".ctx", ".freq"})
    lines = {}
    for key, file in files.items():
        raw = base64.b64decode(file["data"], validate=True)
        check(hashlib.sha256(raw).hexdigest() == file["sha"])
        lines[key] = [json.loads(line) for line in raw.splitlines()]
    check(not lines["-probe.stderr"] and proof["rc"] is None)
    return proof["tags"], lines


def pci(text):
    domain, rest = text.lower().split(":", 1)
    return int(domain, 16), rest


def ms(ns):
    return round(ns / 1e6, 6)


def gaps(readings):
    intervals = [(b[0] - a[0]) for a, b in zip(readings, readings[1:])]
    return list(map(ms, (min(intervals), statistics.median(intervals), max(intervals))))


def local(seconds):
    return datetime.datetime.fromtimestamp(seconds, MSK).isoformat(timespec="microseconds")


def sample_bounds(device, samples, probe_start, capture_end_ns):
    """CLOCK_MONOTONIC bounds within one capture, boot and time namespace."""
    wall, base = probe_start
    if "sample_clock" in device:
        check(device["sample_clock"] == "CLOCK_MONOTONIC")
        check(type(base) is int and type(capture_end_ns) is int)
        start, end = "start_monotonic_ns", "end_monotonic_ns"
        offset = 0
    else:
        # The pinned GEOMETRY1 archive predates local sample stamps.
        start, end = "start_unix_ns", "end_unix_ns"
        offset = round(wall * 1e9) - base
    lo, hi = [], []
    for row in samples:
        check("sample_clock" not in row and {k for k in row if k.endswith("_ns")} == {start, end})
        check(all(type(row[k]) is int and 0 < row[k] < 2**63 for k in (start, end)))
        lo.append(row[start] - offset)
        hi.append(row[end] - offset)
    check(lo and all(a < b for a, b in zip(lo, hi)) and all(a < b for a, b in zip(hi, lo[1:])))
    if "sample_clock" in device:
        check(base <= lo[0] and hi[-1] <= capture_end_ns)
    return lo, hi


def analyse(data):
    tags, lines = load(data)
    rows, nv, freq, ctx = (lines[key] for key in ("-probe.stdout", ".nv", ".freq", ".ctx"))
    check(collections.Counter(r["type"] for r in rows) ==
          dict(cpu=5, device=1, kernel=2, verified=5, sample=200, complete=1))
    check(rows[-1] == dict(type="complete", gpu_observed=True, samples=200))
    check(all(k not in tags for k in ("-probe.end", "complete", "clear", "polls")))
    check(len({v["inv"] for v in tags.values() if "inv" in v}) == 1)
    dev, = [r for r in rows if r["type"] == "device"]
    mapping = tags["mapping"]
    check(dev["ordinal"] == mapping["ordinal"] == 0)
    check(pci(dev["pci_bus_id"]) == pci(mapping["pci"]))
    abort = nv.pop()
    check(abort["abort"] == "board FileNotFoundError")
    check(len(nv) == len(freq) and all(f[2] == 0 for f in freq))
    check(all(n[0] <= n[1] <= f[0] <= f[1] for n, f in zip(nv, freq)))
    check(all(a[1] < b[0] for trace in (nv, freq, ctx) for a, b in zip(trace, trace[1:])))
    occupied = [r for r in ctx if any(r[2])]
    check(all(len(x[2]) == 4 for x in ctx))
    check(all(r[2][0] and r[2][0][0] == tags["worker"]["pid"] and
              not any(r[2][1:]) for r in occupied))
    check(freq[-2][1] <= ctx[-1][0] <= ctx[-1][1] < nv[-1][0] <= freq[-1][1] < abort["t"][1])

    # Retain the archived wall-clock diagnostic independently of sample timing.
    wall, base = tags["-probe.start"]
    offset = round(wall * 1e9) - base
    offsets = [round(v["t"][0] * 1e9) - v["t"][1] - offset
               for v in tags.values() if isinstance(v, dict)]
    samples = [s for s in rows if s["type"] == "sample"]
    lo, hi = sample_bounds(dev, samples, tags["-probe.start"], abort["t"][1])
    begin, end = lo[0], hi[-1]
    measured = [(f, n) for f, n in zip(freq, nv) if begin <= n[0] and f[1] <= end]
    clocks = [f for f, _ in measured]
    check(clocks == [f for f in freq if begin <= f[0] and f[1] <= end])
    within = sum(any(a <= f[0] <= f[1] <= b for a, b in zip(lo, hi)) for f in clocks)
    states = []
    for state, group in itertools.groupby(measured, key=lambda x: (x[0][3], x[1][3][0])):
        part = list(group)
        states.append(dict(sm_mhz=state[0], board0=state[1], count=len(part),
                           first_ms=ms(part[0][0][0]-begin), last_ms=ms(part[-1][0][0]-begin)))
    totals = []
    table = []
    for j in range(10):
        i = 20 * j
        group = samples[i:i+20]
        check(all(s["pair"] == j and s["position"] == p and s["reps"] == 16
                  for p, s in enumerate(group)))
        work = [(s["m"], s["n"], s["k"], s["variant"]) for s in group]
        check(work[:10] == work[10:][::-1] and len(set(work)) == 10)
        if j == 0:
            reference = sorted(work)
        check(sorted(work) == reference)
        a, b = lo[i], hi[i+19]
        totals.append(sum(s["event_ms"] for s in group))
        table.append(dict(pair=j, start_ms=ms(a-begin), end_ms=ms(b-begin), span_ms=ms(b-a),
                          event_ms=round(totals[-1], 6), vs_first_pct=round(100*(totals[-1]/totals[0]-1), 3),
                          sm_mhz=[f[3] for f in clocks if a <= f[0] <= f[1] <= b]))
    check(sum(len(r["sm_mhz"]) for r in table) == len(clocks))
    command = [f for f in freq if base <= f[0]]
    boards = [r[3] for r in nv if base <= r[0]]
    ack = tags["firstack"]
    restored = tags["restored"]
    release = tags["release"]["t"]
    return dict(
        sha256=SHA, files_checked=len(lines), stderr_bytes=0, probe_rc=None,
        probe_complete=True, guard_complete=False, abort=abort["abort"],
        device_and_pci_match=True, ctx_worker_only_on_gpu0=True,
        offset_deviation_ns=[min(offsets), max(offsets)],
        nv_rows=len(nv), freq_rows=len(freq), ctx_rows=len(ctx), occupied_rows=len(occupied),
        ctx_memory_mib=dict(collections.Counter(r[2][0][1] / 2**20 for r in occupied)),
        ready_free_mib=tags["ready"]["free"],
        minimum_command_free_mib=[min(r[i][0] for r in boards) for i in range(4)],
        command_clock_count=len(command), command_gap_ms_min_med_max=gaps(command),
        measured_gap_ms_min_med_max=gaps(clocks), measured_clock_states=states,
        readings_inside_sample=within, series_ms=ms(end-begin), event_ms=round(sum(totals), 6),
        pairs=table, clock_delta_pct=round(100*(clocks[-1][3]/clocks[0][3]-1), 3),
        event_delta_pair6_to_7_pct=round(100*(totals[7]/totals[6]-1), 3),
        last_context_after_series_ms=[ms(x-end) for x in ctx[-1][:2]],
        last_ctx_mib=ctx[-1][2][0][1] / 2**20, last_free_mib=nv[-1][3][0][0],
        last_nv_after_series_ms=[ms(x-end) for x in nv[-1][:2]],
        last_clock_end_after_series_ms=ms(freq[-1][1]-end),
        abort_after_series_ms=ms(abort["t"][1]-end),
        post_after_abort_ms=ms(tags["post"]["t"][1]-abort["t"][1]),
        changed_generation=restored["gen"] != tags["hold"]["gen"],
        changed_miner=restored["pid"] != tags["hold"]["pid"],
        release_msk=local(release[0]), restored_msk=local(restored["t"][0]),
        release_to_restored_ms=ms(restored["t"][1]-release[1]),
        ack_count=ack["count"], ack_recorded_msk=local(ack["t"][0]),
        ack_events_msk_seconds=[local(e[0])[:19] for e in ack["events"]],
        ack_gpu_indices=[e[1] for e in ack["events"]],
        ack_response_ms=[e[2] for e in ack["events"]])


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("Укажите один файл GEOMETRY1.")
    try:
        result = analyse(pathlib.Path(sys.argv[1]).read_bytes())
    except (OSError, ValueError):
        sys.exit("Не удалось прочитать или подтвердить артефакт GEOMETRY1.")
    print(json.dumps(result, indent=2, ensure_ascii=False))
