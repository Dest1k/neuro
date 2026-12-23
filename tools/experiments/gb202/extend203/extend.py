"""One transition in an isolated controller. No cache across requests."""

import marshal
import re


def frozen(report):
    """In-process typed comparison only. Never deserialize captured input."""
    data = report.copy()
    data.pop("fresh_begin_ns", None)
    data.pop("fresh_end_ns", None)
    return marshal.dumps(data, 2)


def extend(root, report, begin, checkpoint, audit):
    """Match the full audit on the common path of pure progress appends."""
    seal, captured = checkpoint
    phase = report["phases"][-1]
    end = phase["last_ns"]
    if (frozen(report) != seal or phase["name"] != "warm_hold" or begin < end
            or set(captured) != set(report["drain_generations"])):
        raise ValueError("changed resume evidence")

    grid = audit.FleetGeometry.from_manifest(report).tiles_per_attempt
    for key, (prefix, last, pending) in captured.items():
        raw = audit._read_output(root / key / "output")
        if not raw.startswith(prefix):
            raise ValueError("rewritten HOLD evidence")
        tail = raw[len(prefix):]
        if not prefix.endswith(b"\n") or any(
                not re.fullmatch(rb"NPROG1 [0-9]{1,19} [0-9]{1,19} 0\n", line)
                for line in tail.splitlines(keepends=True)):
            # An ACK can arrive while the first replay is in progress.
            # Only the original parser validates it against the command.
            return audit._audit(root, report, through_ns=begin)
        tiles = phase["workers"][key]["last_tiles"]
        # The prior read may already include samples at or after end.
        # They were parsed, but were outside the old half-open interval.
        previous, total = last, tiles
        for stamp, count, duty in pending + audit._progress(tail, {}):
            if stamp <= previous or count < total or count % grid:
                raise ValueError("non-monotonic HOLD extension")
            previous, total = stamp, count
            if stamp >= begin:
                continue
            if count != tiles or duty != 0 or stamp - last > 200_000_000:
                raise ValueError("invalid HOLD extension")
            last = stamp
        if begin - last > 200_000_000:
            raise ValueError("missing HOLD coverage")
