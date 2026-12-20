"""Parse HOSTMARKS47 host-only evidence; ordinary T profiles are invalid here."""
import re

CPU = ("wait", "claim_reserve", "prepare", "admission", "callback", "postcheck", "finish")
ISSUE = ("read_frame", "enqueue_panel", "enqueue_scan", "copy_index", "sync_index")
WARMUP = 256
SERIES = 64
_MARKER = b"NHOSTMARKS47 1"
_RECORD = re.compile(rb"NSTEP2( [0-9]{1,19})+")
_INT64_MAX = (1 << 63) - 1


def _check(ok):
    if not ok:
        raise ValueError("invalid HOSTMARKS47 evidence")


def _series_counts(attempts):
    rollover = (attempts + SERIES - 1) // SERIES
    return {0: attempts - rollover, 1: rollover}


def timings(output, attempts):
    """Return CPU/issue aggregates for bytes produced by HOSTMARKS47 H only."""
    _check(type(output) is bytes and type(attempts) is int and attempts > WARMUP)
    # AttemptProfile::write terminates every row. Without this a truncated
    # last integer may be silently accepted as a smaller timing.
    _check(output.endswith(b"\n"))
    lines = output.splitlines()
    _check(len(lines) > 1 and lines[0] == _MARKER)
    measured = gaps = 0
    gap_ns = covered_tail_ns = ordinary_lead_ns = 0
    parsed = {}
    for line in lines[1:]:
        fields = line.split()
        _check(_RECORD.fullmatch(line) and len(fields) == 22)
        key, count, *rest = map(int, fields[1:])
        _check(0 <= key < 2 and key not in parsed and count > 0)
        _check(all(value <= _INT64_MAX for value in (key, count, *rest)))
        host = rest[:7]
        gap_count, gap = rest[7:9]
        device = rest[9:14]
        issue = rest[14:]
        _check(gap_count <= count and (gap_count or gap == 0) and host[4] > 0)
        _check(not any(device))
        _check(issue[0] <= host[3] and 0 < sum(issue[1:]) <= host[4])
        # A gap is charged to its predecessor, from completed to the
        # next submitted. Exclude the last tail and first lead if unknown.
        if gap_count == count:
            tail = sum(host[5:])
            _check(gap >= tail)
            covered_tail_ns += tail
        if key == 0:  # Every ordinary attempt has a measured predecessor.
            ordinary_lead_ns = sum(host[:4])
        gap_ns += gap
        parsed[key] = dict(
            count=count,
            hit=False,
            rollover=bool(key & 1),
            events=False,
            mean_host_us={name: value / count / 1000 for name, value in zip(CPU, host)},
            gap_count=gap_count,
            mean_gap_us=gap / gap_count / 1000 if gap_count else None,
            mean_issue_us={name: value / count / 1000 for name, value in zip(ISSUE, issue)},
            mean_stream_us=None,
        )
        measured += count
        gaps += gap_count
    _check(gap_ns >= covered_tail_ns + ordinary_lead_ns)
    accounted = attempts - WARMUP
    _check(measured == accounted and gaps == accounted - 1)
    _check({key: group["count"] for key, group in parsed.items()} ==
           {key: count for key, count in _series_counts(accounted).items() if count})
    expected_gaps = _series_counts(accounted - 1)
    _check(all(group["gap_count"] == expected_gaps[key] for key, group in parsed.items()))
    return dict(profile="HOSTMARKS47", warmup_attempts=WARMUP, series=SERIES,
                measured=measured, event_samples=0,
                groups=[parsed[key] for key in sorted(parsed)])
