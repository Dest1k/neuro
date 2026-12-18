"""Read the actual C++ gate output for a miss and a hit, with no mining or GPU."""

import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
from fleet_drain import _record_bytes


def check(exe):
    capture = subprocess.check_output([exe, "--drain-trace"], timeout=10)
    traces = capture.replace(b"\r\n", b"\n").strip().split(b"\n\n")
    if len(traces) != 2:
        raise ValueError("expected miss and hit traces")
    # The fixture has an initial trim and one grant followed by two zeroes.
    # No external publication times are measured by this format test.
    commands = {2: (0, 0, 1000), 3: (0, 0, 0), 4: (0, 0, 0)}
    for trace in traces:
        events, snapshots = _record_bytes(trace, commands, generation="b" * 32)
        if (snapshots != {1: 0, 3: 61440, 4: 61440}
                or events[3][3] != events[2][0] or events[4][1:4] != events[3][1:4]):
            raise ValueError("native tile snapshot did not follow completion")
        try:
            _record_bytes(trace, commands, generation="c" * 32)
        except ValueError:
            continue
        raise ValueError("accepted another worker's output")


if __name__ == "__main__":
    check(sys.argv[1])
