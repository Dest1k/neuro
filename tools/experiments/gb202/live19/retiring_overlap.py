"""Offline reconciliation of two saved snapshots of the same 25 NVML calls.

Times are wall intervals around calls, including any scheduler delay.
There is no inference about the driver or about simultaneous GPU execution.
"""


def overlap(first, late):
    if (len(first) != 26 or len(late) != 26 or type(first[0]) is not int
            or type(late[0]) is not int or first[0] <= 0 or first[0] != late[0]):
        raise ValueError("different or malformed sample")
    pending, missing, spans = [], [], []
    for slot, (prior, final) in enumerate(zip(first[1:], late[1:], strict=True)):
        for start, end in (prior, final):
            if (type(start) is not int or type(end) is not int or start < -1
                    or (end != -1 and not 0 <= start <= end)):
                raise ValueError("bad interval")
        start, end = final
        if prior[0] != start or (prior[1] >= 0 and prior[1] != end):
            raise ValueError("changed call history")
        if start == -1:
            missing.append(slot)
        elif end == -1:
            raise ValueError("late snapshot still incomplete")
        elif prior[1] == -1:
            pending.append(slot)
            spans.append((start, end))
    common = 0
    if spans:
        common = max(0, min(b for a, b in spans) - max(a for a, b in spans))
    return dict(pending_slots=pending, never_started=missing, common_ns=common,
                durations_ns=[b - a for a, b in spans])
