"""Read the actual C++ gate output for a miss and a hit, with no mining or GPU."""

import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
from fleet_drain import _record_bytes


def check(exe):
    capture = subprocess.check_output([exe, "--drain-trace"], timeout=10)
    # Keep both final record terminators. The fixture emits a blank line
    # after each trace, including the last one.
    lines = capture.replace(b"\r\n", b"\n").splitlines(keepends=True)
    if len(lines) != 10 or lines[4] != b"\n" or lines[9] != b"\n":
        raise ValueError("expected complete miss and hit traces")
    traces = (b"".join(lines[:4]), b"".join(lines[5:9]))
    # The fixture has an initial trim and one grant followed by two zeroes.
    # No external publication times are measured by this format test.
    commands = {2: (0, 0, 1000), 3: (0, 0, 0), 4: (0, 0, 0)}
    for trace in traces:
        events, snapshots = _record_bytes(trace, commands, generation="b" * 32)
        if (snapshots != {1: 0, 3: 61440, 4: 61440}
                or events[3][3] != events[2][0] or events[4][1:4] != events[3][1:4]):
            raise ValueError("native tile snapshot did not follow completion")
        for damaged, generation in ((trace, "c" * 32), (trace[:-1], "b" * 32)):
            try:
                _record_bytes(damaged, commands, generation=generation)
            except ValueError:
                continue
            raise ValueError("accepted a foreign or incomplete trace")


if __name__ == "__main__":
    check(sys.argv[1])
