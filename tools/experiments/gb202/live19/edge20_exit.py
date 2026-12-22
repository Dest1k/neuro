"""Replay a CPU fixture's records. No operational authority or device access."""
import math


def complete_exit(report):
    """Check a single, already bound fixture run, never a service return code alone."""
    if type(report) is not dict or report.get("mode") != "ordered":
        return False
    if report.get("empty") is not True or type(report.get("rc")) is not int or report["rc"]:
        return False
    order = ("target", "enter", "exit", "departed", "witness")
    records = report.get("records")
    if type(records) is not dict or records.keys() != set(order):
        return False
    if any(type(records[k]) is not dict for k in order):
        return False
    if any(records[k].get("foreground") is not True for k in ("enter", "exit")):
        return False
    status = records["witness"].get("status")
    if type(status) is not int or status != 0:
        return False
    stamps = [records[k].get("ms") for k in order] + [report.get("stop_ms")]
    if any(type(t) not in (int, float) or not 0 <= t < 3500 or not math.isfinite(t) for t in stamps):
        return False
    return all(x < y for x, y in zip(stamps, stamps[1:]))
