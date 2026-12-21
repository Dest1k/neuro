"""Replay recorded classifications on separate synthetic monotonic clocks."""
from collections import Counter
import json
from pathlib import Path
import runpy
from statistics import median


HERE = Path(__file__).resolve().parent
paired_window48 = runpy.run_path(str(HERE.parents[3] / "clock_sockets48.py"))["paired_window48"]
STATES = {"paired", "sender", "send-queue", "receive-queue", "unmatched",
          "unowned", "transition", "listeners", "listener-address", "duplicate"}


def replay(rows, expected):
    clock = 0
    events = iter(rows)

    def sample():
        nonlocal clock
        state, stamp = next(events, (None, None))
        if state not in STATES or type(stamp) is not int or stamp <= clock:
            raise ValueError("invalid or truncated observation")
        clock = stamp
        return state

    passed, history = paired_window48(sample, lambda: clock)
    if passed is not expected or [list(item) for item in history] != rows:
        raise ValueError("verdict or stopping point differs from the recording")
    return history


def summarize(series):
    counts, lengths = Counter(), Counter()
    durations = []
    accepted = consecutive = longest = best_pair_run = 0
    for verdict, rows in series:
        history = replay(rows, verdict)
        lengths[len(history)] += 1
        durations.append(history[-1][1])
        accepted += verdict
        consecutive = consecutive + 1 if verdict else 0
        longest = max(longest, consecutive)
        run = 0
        for state, _ in history:
            counts[state] += 1
            run = run + 1 if state == "paired" else 0
            best_pair_run = max(best_pair_run, run)
    return dict(windows=len(durations), passed=accepted, longest_passing_run=longest,
                samples=sum(counts.values()), states=dict(counts), longest_paired_in_window=best_pair_run,
                windows_by_sample_count=dict(lengths),
                duration_ms=dict(minimum=min(durations)/1e6, median=median(durations)/1e6,
                                 maximum=max(durations)/1e6))


def report(data):
    passive = []
    active_counts = Counter()
    previous = -1
    for start, active, queued, unknown, verdict, rows in data["passive"]:
        if (any(type(x) is not int for x in (start, active, queued, unknown))
                or start <= previous or active <= 0 or queued != 0 or unknown != 0):
            raise ValueError("unexpected passive sample metadata")
        previous = start
        active_counts[active] += 1
        passive.append((verdict, rows))
    if len(passive) != 12:
        raise ValueError("incomplete passive series")
    return dict(refusal=summarize([(False, data["refusal"])]),
                passive=summarize(passive), windows_by_active_count=dict(active_counts))


if __name__ == "__main__":
    print(json.dumps(report(json.loads((HERE / "readings.json").read_bytes())), indent=2))
