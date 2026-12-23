"""Synthetic CPU cost comparison; this is not an operational B37 measurement."""
import json
from pathlib import Path
from statistics import median
import sys
from time import perf_counter_ns

sys.path.insert(0, str(Path(__file__).resolve().parent))

from prefix import PrefixReplay, full_demo, tail_demo

GEN = "a" * 32


def workload(calls):
    commands = {seq: (seq * 10, seq * 10 + 1, 0) for seq in range(1, 1287)}
    lines = []
    for seq in commands:
        lines.append(f"P {seq}\n".encode())
        if seq % 6 == 0 or seq == 1286:
            lines.append(f"D {seq} {GEN} 7\n".encode())
    base = b"".join(lines)
    return commands, [base + b"".join(f"P append-{index}\n".encode()
                                      for index in range(extra)) for extra in range(calls)]


def run(rounds=40, calls=6):
    if type(rounds) is not int or rounds <= 0 or type(calls) is not int or calls < 2:
        raise ValueError("invalid benchmark dimensions")
    commands, outputs = workload(calls)
    full_demo(outputs[-1], GEN, commands)
    warm = PrefixReplay()
    for output in outputs:
        warm.replay(output, GEN, commands, full_demo, tail_demo)
    full_times, cached_times = [], []
    full_visits = cached_visits = 0
    for _ in range(rounds):
        begin = perf_counter_ns()
        for output in outputs:
            full_visits += full_demo(output, GEN, commands).lines
        full_times.append(perf_counter_ns() - begin)

        cache = PrefixReplay()
        begin = perf_counter_ns()
        final = None
        previous_lines = 0
        for output in outputs:
            final = cache.replay(output, GEN, commands, full_demo, tail_demo)
            current_lines = output.count(b"\n")
            if cache.tail_calls and output is not outputs[0]:
                cached_visits += current_lines - previous_lines
            else:
                cached_visits += current_lines
            previous_lines = current_lines
        cached_times.append(perf_counter_ns() - begin)
        expected = full_demo(outputs[-1], GEN, commands)
        if final != expected:
            raise RuntimeError("cached result differs")
    full_median = median(full_times)
    cached_median = median(cached_times)
    return dict(schema="replay201.synthetic.v1", frames=1286,
                lines_per_first_scan=outputs[0].count(b"\n"), calls_per_round=calls,
                rounds=rounds, output_bytes=len(outputs[0]),
                full_line_visits=full_visits, cached_line_visits=cached_visits,
                line_visit_reduction=1 - cached_visits / full_visits,
                full_median_ms=full_median / 1e6,
                cached_median_ms=cached_median / 1e6,
                median_speedup=full_median / cached_median)


if __name__ == "__main__":
    print(json.dumps(run(), sort_keys=True))
