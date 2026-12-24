# SPDX-License-Identifier: MIT
"""Bounded offline analysis of whole reader359 NDJSON lines. No I/O."""
import json


def _uint(value, name):
    if type(value) is not int or value < 0:
        raise ValueError(name)
    return value


def _object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


def _report_runs(report, elapsed):
    raw_runs = report.get("callback_runs")
    if not isinstance(raw_runs, list):
        raise ValueError("callback_runs")
    runs = []
    previous = None
    for raw in raw_runs:
        if not isinstance(raw, dict):
            raise ValueError("callback run")
        phase = raw.get("phase")
        if type(phase) is not str or not phase:
            raise ValueError("callback phase")
        first = _uint(raw.get("first_ns"), "run first_ns")
        last = _uint(raw.get("last_ns"), "run last_ns")
        count = _uint(raw.get("count"), "run count")
        if (count < 1 or last < first or last > elapsed
                or (count == 1 and last != first)):
            raise ValueError("invalid callback run")
        if previous is not None and (previous[0] > first or previous[1] > first):
            raise ValueError("callback run order")
        runs.append({"phase": phase, "first_ns": first, "last_ns": last,
                     "count": count})
        previous = (first, last)
    return runs


def _merge_report(report, runs, state):
    if report.get("schema") != "reader359.v1":
        raise ValueError("reader schema")
    elapsed = _uint(report.get("elapsed_ns"), "elapsed_ns")
    slice_start = _uint(report.get("slice_start_ns"), "slice_start_ns")
    if slice_start > elapsed:
        raise ValueError("slice order")
    if state["previous_elapsed"] is not None:
        if (elapsed < state["previous_elapsed"]
                or slice_start < state["previous_slice_start"]):
            raise ValueError("report order")
    state["previous_elapsed"] = elapsed
    state["previous_slice_start"] = slice_start

    local_runs = _report_runs(report, elapsed)
    packets = _uint(report.get("packets"), "packets")
    phases = report.get("phases")
    if not isinstance(phases, dict):
        raise ValueError("phases")
    phase_counts = {}
    for phase, count in phases.items():
        if type(phase) is not str or not phase:
            raise ValueError("phase name")
        phase_counts[phase] = _uint(count, "phase count")
    if sum(phase_counts.values()) != packets:
        raise ValueError("packet/phase mismatch")
    retained = sum(run["count"] for run in local_runs)
    retained_phases = {}
    for run in local_runs:
        phase = run["phase"]
        retained_phases[phase] = retained_phases.get(phase, 0) + run["count"]
    if any(count > phase_counts.get(phase, 0)
           for phase, count in retained_phases.items()):
        raise ValueError("phase/run mismatch")
    omitted = _uint(report.get("omitted_runs"), "omitted_runs")
    if retained + omitted > packets or (not omitted and retained != packets):
        raise ValueError("packet/run mismatch")
    runs.extend(local_runs)

    outcome = report.get("outcome")
    if outcome != "deadline":
        state["unknown"].add("outcome")
    if omitted:
        state["unknown"].add("history")
    if _uint(report.get("iteration_gaps"), "iteration_gaps"):
        state["unknown"].add("iteration_gaps")
    if _uint(report.get("expiries"), "expiries") or report.get("tail_expired") is True:
        state["unknown"].add("expiry")
    return outcome


def _span(envelopes):
    if not envelopes:
        return 0
    merged = []
    for start, end in sorted(envelopes):
        if merged and start <= merged[-1][1]:
            previous = merged.pop()
            merged.append((previous[0], max(previous[1], end)))
        else:
            merged.append((start, end))
    return sum(end - start for start, end in merged)


def _phase_slice(runs, start_ns, end_ns):
    phases = {}
    bounded = False
    for run in runs:
        phase = run["phase"]
        first, last, count = run["first_ns"], run["last_ns"], run["count"]
        if last < start_ns or first >= end_ns:
            continue
        left, right = max(first, start_ns), min(last, end_ns)
        if start_ns <= first and last < end_ns:
            lower = upper = count
        else:
            inside = int(start_ns <= first < end_ns)
            outside = int(first < start_ns or first >= end_ns)
            if last != first:
                inside += int(start_ns <= last < end_ns)
                outside += int(last < start_ns or last >= end_ns)
            lower, upper = inside, count - outside
        if upper < lower or upper < 0:
            raise ValueError("impossible run bounds")
        if upper == 0:
            continue
        row = phases.setdefault(phase, {
            "runs": 0, "packets_lo": 0, "packets_hi": 0,
            "envelope_ns": 0, "envelopes": [],
        })
        row["runs"] += 1
        row["packets_lo"] += lower
        row["packets_hi"] += upper
        row["envelopes"].append([left, right])
        bounded |= lower != upper
    for row in phases.values():
        row["envelope_ns"] = _span(row["envelopes"])
    return phases, bounded


def analyze_lines(lines, start_ns, end_ns):
    _uint(start_ns, "start_ns")
    _uint(end_ns, "end_ns")
    if start_ns >= end_ns:
        raise ValueError("expected a nonempty half-open window")
    runs = []
    state = {
        "previous_elapsed": None,
        "previous_slice_start": None,
        "unknown": set(),
    }
    bound = False
    ended = False
    terminal_report = False
    for line_number, line in enumerate(lines, 1):
        if not line.strip():
            continue
        if ended:
            raise ValueError("record after end")
        try:
            record = json.loads(line, object_pairs_hook=_object)
        except (json.JSONDecodeError, UnicodeError, ValueError) as error:
            raise ValueError(f"invalid NDJSON line {line_number}") from error
        if not isinstance(record, dict):
            raise ValueError(f"invalid NDJSON line {line_number}")
        event = record.get("event")
        if event == "bound":
            if bound or runs:
                raise ValueError("duplicate or late bound")
            _uint(record.get("origin_monotonic_ns"), "origin_monotonic_ns")
            bound = True
            continue
        if not bound:
            raise ValueError("missing bound")
        if event == "end":
            ended = True
            continue
        if event is not None:
            raise ValueError("unknown event")
        if terminal_report:
            raise ValueError("report after terminal outcome")
        outcome = _merge_report(record, runs, state)
        terminal_report |= outcome != "deadline"
    if not bound:
        raise ValueError("missing bound")
    if not ended and not terminal_report:
        state["unknown"].add("truncated")
    phases, bounded = _phase_slice(runs, start_ns, end_ns)
    unknown = sorted(state["unknown"])
    if unknown:
        outcome = "incomplete"
    elif not phases:
        outcome = "no_data"
    elif bounded:
        outcome = "bounded"
    else:
        outcome = "exact"
    return {
        "schema": "slicetime403.v1",
        "window": {"start_ns": start_ns, "end_ns": end_ns},
        "outcome": outcome,
        "complete": not unknown,
        "unknown": unknown,
        "phases": phases,
    }
