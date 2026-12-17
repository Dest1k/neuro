"""Parse opt-in NSTEP1 aggregates from an isolated fixed-grant run."""
import re

CPU = ("wait", "claim_reserve", "prepare", "admission", "callback", "postcheck", "finish")
GPU = ("upload_noise", "fullk", "scan", "read_index", "winner")
WARMUP = 256
STRIDE = 61


def _check(ok):
    if not ok:
        raise ValueError("invalid or incomplete NSTEP1 evidence")


def timings(output, attempts):
    """Treat host and CUDA durations as separate, overlapping clocks."""
    _check(type(attempts) is int and attempts > WARMUP)
    parsed = {}
    n = sampled = gaps = 0
    for line in output.splitlines():
        if not line.startswith(b"NSTEP"):
            continue
        _check(re.fullmatch(rb"NSTEP1( [0-9]{1,19}){16}", line))
        key, count, *rest = map(int, line.split()[1:])
        _check(0 <= key < 8 and key not in parsed and count > 0)
        host = rest[:7]
        gap_count, gap = rest[7:9]
        device = rest[9:]
        events, hit, rollover = bool(key & 4), bool(key & 2), bool(key & 1)
        _check(gap_count <= count and (gap_count or gap == 0) and host[4] > 0)
        _check((events and device[1] > 0 and (hit or device[-1] == 0))
               or (not events and not any(device)))
        parsed[key] = dict(count=count, hit=hit, rollover=rollover, events=events,
                           mean_host_us={k: v / count / 1000 for k, v in zip(CPU, host)},
                           gap_count=gap_count, mean_gap_us=gap / gap_count / 1000 if gap_count else None,
                           mean_stream_us={k: v / count / 1000 for k, v in zip(GPU, device)}
                           if events else None)
        n += count
        gaps += gap_count
        sampled += count if events else 0
    _check(n == attempts - WARMUP and sampled == (n + STRIDE - 1) // STRIDE and gaps == n - 1)
    return dict(warmup_attempts=WARMUP, stride=STRIDE, measured=n, event_samples=sampled,
                groups=[parsed[k] for k in sorted(parsed)])
