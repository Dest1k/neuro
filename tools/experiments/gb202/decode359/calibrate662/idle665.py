"""Validate one idle interval without issuing requests or reading the clock."""

import re


_NUMBERS = ("pid", "at", "revision", "admitted", "completed", "unknown",
            "active", "pending", "refused")
_FIELDS = frozenset((*_NUMBERS, "generation", "interval"))


def _require(ok, reason):
    if not ok:
        raise ValueError(reason)


def _interval(value):
    _require(type(value) in (tuple, list) and len(value) == 2
             and all(type(n) is int for n in value) and 0 < value[0] < value[1],
             "invalid interval")
    return tuple(value)


def _snapshot(row):
    # A previous activation-local cancellation may be present in status420.
    # No new cancellation, exception to the balance or slot is authorized.
    extended = _FIELDS | {"cancelled", "cancelled_slot"}
    _require(type(row) is dict and row.keys() in (_FIELDS, extended), "unexpected fields")
    if "cancelled" in row:
        _require(type(row["cancelled"]) is int and row["cancelled"] > 0
                 and type(row["cancelled_slot"]) is str
                 and re.fullmatch("[a-f0-9]{64}", row["cancelled_slot"]), "bad history")
    row = row.copy()
    _require(all(type(row[k]) is int and row[k] >= 0 for k in _NUMBERS)
             and 1 < row["pid"] < 2**31 and row["at"] > 0
             and type(row["generation"]) is str
             and re.fullmatch("[0-9a-f]{32}", row["generation"]), "invalid status")
    _require(row["admitted"] == row["active"] + row["completed"] + row["unknown"]
             + row.get("cancelled", 0),
             "unbalanced admissions")
    if row["interval"] is not None:
        _require(type(row["interval"]) is list, "expected interval array")
        row["interval"] = _interval(row["interval"])
        start, end = row["interval"]
        _require(start <= row["at"] < end, "outside interval")
    return row


class Idle:
    """Consume ordered snapshots from one gateway, once, in a single thread.

    The caller authenticates the initial activation, revision and unknown count,
    checks read freshness and separately protects and restores service.
    """

    def __init__(self, open_row, *, unknown_floor, cancelled=()):
        row = _snapshot(open_row)
        _require(row["interval"] is None, "not initially open")
        _require(type(unknown_floor) is int and row["unknown"] == unknown_floor,
                 "unverified history")
        actual = (row["cancelled"], row["cancelled_slot"]) if "cancelled" in row else ()
        _require(cancelled == actual and (not actual or type(cancelled[0]) is int),
                 "unreconciled cancellation")
        self._revision = row["revision"]
        self._last = row
        self._phase = "drain"

    @property
    def latest(self):
        return self._last["at"]

    def _next(self, row, phase, offset):
        old = self._last
        previous, self._phase = self._phase, "failed"
        _require(previous == phase, "out of sequence")
        new = _snapshot(row)
        _require(new["revision"] == self._revision + offset and new["at"] > old["at"]
                 and all(new[k] == old[k] for k in ("pid", "generation", "unknown"))
                 and new.get("cancelled") == old.get("cancelled")
                 and new.get("cancelled_slot") == old.get("cancelled_slot"),
                 "changed activation, history or order")
        _require(all(new[k] >= old[k] for k in ("admitted", "completed", "refused")),
                 "counter regression")
        return old, new

    def drain(self, row, interval):
        """Return False while prior work remains. Stop calling at the first True."""
        old, new = self._next(row, "drain", 1)
        lease = _interval(interval)
        _require(new["interval"] == lease and (old["at"] < lease[0]
                 if old["interval"] is None else old["interval"] == lease),
                 "unrelated closure")
        _require(new["admitted"] == old["admitted"] and new["pending"] <= old["pending"],
                 "new work during drain")
        idle = new["active"] == new["pending"] == 0
        self._last, self._phase = new, "idle" if idle else "drain"
        return idle

    def check(self, row):
        """After drain, only the timestamp and non-admitting refusals may change."""
        old, new = self._next(row, "idle", 1)
        _require(new == dict(old, at=new["at"], refused=new["refused"]), "idle state changed")
        self._last, self._phase = new, "idle"
        return True

    def reopened(self, row, *, recovering=False):
        """Accept normal service traffic on the first open snapshot, then stop."""
        _, new = self._next(row, "drain" if recovering else "idle", 2)
        _require(new["interval"] is None, "still closed")
        self._last, self._phase = new, "done"
        return True

    def unchanged(self, row):
        """Recovery only, after independent proof that closure never took effect."""
        old, new = self._next(row, "drain", 0)
        _require(old["interval"] is new["interval"] is None, "closure observed")
        self._last, self._phase = new, "unchanged"
        return True

    def serving(self, row):
        """Post-health snapshot. New service traffic is allowed after opening."""
        if self._phase == "unchanged":
            _, new = self._next(row, "unchanged", 0)
        else:
            _, new = self._next(row, "done", 2)
        _require(new["interval"] is None, "closed during verification")
        self._last, self._phase = new, "verified"
        return True
