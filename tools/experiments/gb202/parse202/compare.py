"""Differential checks against the BOUNDED193 per-rank progress parser."""
from pathlib import Path
import sys
import time
from statistics import median

sys.path.insert(0, str(Path(__file__).resolve().parent))
from parse_progress import parse_progress


def compare(package, archive):
    if not __debug__:
        raise ValueError("assertions required")
    sys.path.insert(0, str(package))
    from verify_fleet_window import _progress

    def reference(buf):
        # Only the call sites discarding the resume dictionary are comparable.
        return _progress(buf, {})

    def verify(data):
        try:
            expected = reference(data)
        except (ValueError, RuntimeError, AssertionError):
            try:
                parse_progress(data)
            except ValueError:
                return
            raise AssertionError("malformed progress accepted")
        assert expected == parse_progress(data)

    examples = [b"", b"NPROG1", b"NPROG1 ", b"NPROG1 0 0 -2", b"NPROG1 1 1 +1000",
                b"NPROG1 1 0 0 0", b"NPROG1 x 1 1000", b"NPROG1\t1 1 1",
                b"NPROG1  100\t1 1\r\nNPROG1 101 2 0", b"NRESUME1 1 2 3 4",
                b"ignored NPROG1 -1 1 0", b"NPROG1 42 17 1000\nNPROG1 42 17 0"]
    for entry in examples:
        verify(entry)
    for stamp in (-1, 0, 1, 2, 2**63):
        for tiles in (-1, 0, 1, 2):
            for duty in (-3, -2, -1, 0, 1, 1000, 1001):
                verify(b"NPROG1 1 1 0\nNPROG1 %d %d %d" % (stamp, tiles, duty))

    inputs = [(archive / k / "output").read_bytes() for k in "0123"]
    for data in inputs:
        verify(data)
        for end in range(max(0, len(data) - 128), len(data)):
            verify(data[:end])
    print("counts", [len(reference(data)) for data in inputs])
    timings = {reference: [], parse_progress: []}
    for fn in (reference, parse_progress, parse_progress, reference) * 4:
        start = time.perf_counter_ns()
        for _ in range(10):
            for data in inputs:
                fn(data)
        timings[fn].append((time.perf_counter_ns() - start) / 10**7)
    for fn, runs in timings.items():
        print(fn.__name__, "median ms for four outputs", median(runs), "range", min(runs), max(runs))


if __name__ == "__main__":
    compare(*(Path(p).resolve() for p in sys.argv[1:]))
