"""Offline calendar diagnostics before a spend. Never grants admission."""

from typing import NamedTuple


class Conflict(NamedTuple):
    unit: str
    due_us: int
    margin_us: int


def conflicts(rows, *, sampled_us, preparation_us):
    """Report every collision, including equality, in guest realtime.

    sampled_us is the end of the read. preparation_us covers the maximum
    delay until the in-guest check. Keep the independent live checks even
    when this diagnostic finds nothing. No owned recovery timer exists yet.
    """
    if type(sampled_us) is not int or sampled_us <= 0:
        raise ValueError("invalid guest time")
    if type(preparation_us) is not int or preparation_us < 0:
        raise ValueError("invalid preparation bound")
    limit = sampled_us + preparation_us + 310_000_000
    required = {"apt-daily.timer", "fwupd-refresh.timer"}
    seen = set()
    result = []
    for row in rows:
        unit, due = row["unit"], row["next"]
        if type(unit) is not str or not unit.endswith(".timer") or unit in seen:
            raise ValueError("invalid timer inventory")
        seen.add(unit)
        if due is not None and (type(due) is not int or due < 0):
            raise ValueError("invalid next activation")
        if unit == "apt-daily-upgrade.timer" and due:
            raise ValueError("unexpected scheduled upgrade")
        if not due:
            if unit in required:
                raise ValueError("missing required activation")
            continue
        if unit == "sysstat-collect.timer":
            continue
        if due <= limit:
            result.append(Conflict(unit, due, due - limit))
    if not required <= seen:
        raise ValueError("incomplete timer inventory")
    return sorted(result, key=lambda item: (item.due_us, item.unit))
