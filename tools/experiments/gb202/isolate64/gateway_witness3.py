"""One application barrier. Direct paths, transport and engine are checked independently."""

import re


def require(test):
    if not test:
        raise ValueError("unverified application barrier")


def check(row, pid, generation, begin, end):
    fields = {
        "at",
        "pid",
        "admitted",
        "completed",
        "active",
        "unknown",
        "refused",
        "pending",
        "revision",
    }
    require(type(row) is dict and row.keys() == fields | {"generation", "interval"})
    require(all(type(row[k]) is int and row[k] >= 0 for k in fields))
    require(row["pid"] == pid and row["generation"] == generation)
    require(row["admitted"] == row["active"] + row["completed"] + row["unknown"])
    require(type(begin) is int and type(end) is int)
    require(0 < begin <= row["at"] <= end < begin + 10**9)
    lease = row["interval"]
    if lease is not None:
        require(type(lease) is list and len(lease) == 2)
        require(all(type(x) is int for x in lease))
        require(0 < lease[0] <= begin and end < lease[1])


class Barrier:
    """Track one continuous closure in one generation.

    The operation controller verifies the independent return timer and reserve
    before passing the allowed duration. Only extend can adopt a new revision.
    Any bad ordinary observation permanently ends the barrier.
    """

    @classmethod
    def archived(cls, pid, generation, before, begin, end, *, reconciled=None,
                 prepared=None):
        """Replay a saved observation under the original five-minute contract."""
        saved = cls(pid, generation, before, begin, end, max_lease_ns=300 * 10**9,
                    reconciled=reconciled, prepared=prepared)
        saved._archived = True
        return saved

    def __init__(self, pid, generation, before, begin, end, *, max_lease_ns,
                 reconciled=None, prepared=None):
        require(type(max_lease_ns) is int and max_lease_ns > 0)
        require(type(pid) is int and pid > 1)
        require(type(generation) is str and re.fullmatch("[a-f0-9]{32}", generation))
        check(before, pid, generation, begin, end)
        require(before["interval"] is None)
        # A previous open observation is a lower bound for history. It proves
        # no delivery. Only the fresh edge below is used throughout the drain.
        if prepared is not None:
            require(reconciled is None and type(prepared) is tuple and len(prepared) == 3)
            prior, lo, hi = prepared
            check(prior, pid, generation, lo, hi)
            require(hi < begin and prior["interval"] is None)
            require(prior["revision"] == before["revision"])
            for field in ("admitted", "completed", "unknown", "refused"):
                require(before[field] >= prior[field])
        elif before["unknown"] or reconciled is not None:
            # Callers with an already reconciled snapshot must still bind it
            # to that exact read. Never synthesize a proof of delivery.
            require(type(reconciled) is tuple and len(reconciled) == 4)
            require(all(type(reconciled[i]) is int for i in (0, 2, 3)))
            require(reconciled == (pid, generation, before["at"], before["unknown"]))
        self.pid = pid
        self.generation = generation
        self.base = dict(before)
        self.last = self.base
        self.end = end
        self._max_lease_ns = max_lease_ns
        self._archived = False
        self.lease = None
        self.failed = False

    def _closed(self, row, begin, end, lease):
        check(row, self.pid, self.generation, begin, end)
        require(self.end < begin)
        require(row["unknown"] == self.base["unknown"])
        require(type(lease) is tuple and all(type(x) is int for x in lease))
        require(row["interval"] is not None and tuple(row["interval"]) == lease)
        for key in ("admitted", "completed", "refused"):
            require(row[key] >= self.last[key])
        if self.lease is not None:
            require(row["admitted"] == self.last["admitted"])

    def observe(self, row, begin, end, lease):
        require(not self.failed)
        self.failed = True
        self._closed(row, begin, end, lease)
        if self.lease is None:
            require(row["revision"] == self.base["revision"] + 1)
            require(self.end < lease[0] and 0 < lease[1] - lease[0] <= self._max_lease_ns)
            self.lease = lease
        else:
            require(lease == self.lease and row["revision"] == self.last["revision"])
        self.end = end
        self.last = dict(row)
        self.failed = False
        return row["active"] == row["pending"] == 0

    def extend(self, row, begin, end, *, lease, max_lease_ns, idle=False):
        """Adopt one verified extension before the old cutoff and first header.

        The controller binds the phase. An idle extension needs two quiet reads.
        A rejected proposal leaves the previous interval and witness intact.
        The caller must handle an uncertain gateway change as a failure.
        """
        require(not self.failed and not self._archived and self.lease is not None)
        require(type(idle) is bool)
        require(idle == (self.last["active"] == self.last["pending"] == 0))
        require(type(max_lease_ns) is int and max_lease_ns > 0)
        self._closed(row, begin, end, lease)
        if idle:
            require(row["active"] == row["pending"] == 0)
        require(row["revision"] == self.last["revision"] + 1)
        require(lease[0] == self.lease[0] and end < self.lease[1] < lease[1])
        require(lease[1] - lease[0] <= max_lease_ns)
        self.last, self.end, self.lease, self._max_lease_ns = dict(row), end, lease, max_lease_ns
        return row["active"] == row["pending"] == 0
