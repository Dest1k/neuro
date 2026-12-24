# SPDX-License-Identifier: MIT
"""De-identified DSpark observations from the closed reverse comparison."""
import json
from pathlib import Path
import sys

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import area_pair, counter_points, joint_pair, phase_area, progress
else:
    from . import area_pair, counter_points, joint_pair, phase_area, progress


def _stream(r, second):
    require = joint_pair.require
    start, body, first, last, usage, done, finish = [
        r[k + "_ns"] for k in ("start", "body", "content_first", "content_last",
                                "usage", "done", "finish")]
    require(all(type(t) is int and t >= 0 for t in (start, body, first, last, usage, done, finish)))
    require(start <= body <= first <= last <= usage <= done <= finish and body < usage)
    require(r["prompt_tokens"] == 371 and r["completion_tokens"] == 192)
    rows = r.get("usage_samples")
    visible = r["chunk_ns"]
    require(isinstance(visible, list) and visible and visible[0] == first and visible[-1] == last)
    out = dict(first_content_ns=first-start, body_to_content_ns=first-body,
               content_span_ns=last-first, elapsed_ns=finish-start,
               visible_groups=len(visible), longest_gap_ns=max(
                   (b-a for a, b in zip(visible, visible[1:])), default=0))
    if rows is None or rows == []:
        out["mode"] = "unobserved"
        return out, None, None
    mode, missing, points = counter_points.counter_points(rows, body, usage, 192)
    # Every visible event must have come from a choice. Role-only and
    # finish choices may add samples. Equal timestamps must retain multiplicity.
    arrivals = iter(t for t, _ in rows)
    for t in visible:
        require(any(stamp == t for stamp in arrivals))
    out.update(mode=mode, missing=missing, choices=len(rows))
    if points is None:
        return out, None, None
    out.update(increments=len(points), max_increment=max(c-p for (_, c), p in
               zip(points, [0] + [n for _, n in points[:-1]], strict=True)))
    # Anchor progress to each request body. Use the same second-stream
    # landmarks for partitioning both clients within one window.
    areas = phase_area.area(body, usage, [(body+t, n) for t, n in points],
                            second["body_ns"], second["content_first_ns"])
    return out, points, (192, *areas)


def metrics(a, b):
    """Match clients by body order. Never fill gaps using terminal usage."""
    data, series, areas = {}, {}, {}
    for leg, reports in (("A", a), ("B", b)):
        joint_pair.require(len(reports) == 2 and reports[0]["body_ns"] < reports[1]["body_ns"])
        streams = [_stream(r, reports[1]) for r in reports]
        data[leg], series[leg], areas[leg] = (list(field) for field in zip(*streams))
    comparisons = []
    for left, right in zip(series["A"], series["B"], strict=True):
        if left is None or right is None:
            comparisons.append(None)
            continue
        row = progress.compare(left, right)
        row["longest_strictly_late_run"] = progress.run_lag(left, right, 0)
        comparisons.append(row)
    data.update(progress_b_minus_a=comparisons, signed_area_ns=None)
    if all(comparisons):
        result = area_pair.paired(areas["A"], areas["B"])
        # Exact integer numerator. Each threshold is a step of the observed
        # counter, not a timestamp of an individual token.
        data["signed_area_ns"] = dict(denominator=192,
            phase_numerators=[[int(n*192) for n in client] for client in result["phases"]],
            total_numerators=[int(n*192) for n in result["totals"]])
    return data


def report(root):
    (ra, ia), (rb, ib) = joint_pair.paired_reports(root, reverse=True)
    data = metrics(ra, rb)
    data.update(order="BA", text_silence={"A": joint_pair._summary(ra, ia),
                                         "B": joint_pair._summary(rb, ib)})
    return data


if __name__ == "__main__":
    try:
        path, = sys.argv[1:]
        print(json.dumps(report(path), sort_keys=True, allow_nan=False))
    except (OSError, ValueError, TypeError, KeyError, SyntaxError, AttributeError, IndexError):
        raise SystemExit("Missing or inconsistent reverse pair evidence") from None
