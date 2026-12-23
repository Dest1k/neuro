"""Adapt two pre-bound LIVE19 marker records to the existing ControlSlot.

Call after the existing route, profile and source authorization. The supplied
reader retains the protected-file checks. This adapter performs no IO itself.
"""

import re

from control_witness import CohortPlan


class Slot95Marker:
    def __init__(self, plan, *, boot_id, gateway_generation, read, clock,
                 maintenance_interval):
        entries = CohortPlan(plan).entries
        if len(entries) != 2:
            raise ValueError("two-RID plan required")
        if type(boot_id) is not bytes or not boot_id:
            raise ValueError("boot identity")
        if (type(gateway_generation) is not str
                or re.fullmatch("[0-9a-f]{32}", gateway_generation) is None):
            raise ValueError("gateway generation")
        self._plan = tuple(tuple(entry.items()) for entry in entries.values())
        self._rids = frozenset(entries)
        self._boot = boot_id
        self._generation = gateway_generation.encode("ascii")
        self._read = read
        self._clock = clock
        self._maintenance_interval = maintenance_interval

    def bind(self, *, local, peer, ids, size, controlled, generation,
             initial_body, expectations):
        def match(interval, revision):
            if (controlled != [b"live19"] or not generation or initial_body
                    or expectations != [b"100-continue"]):
                return None
            if (not peer or not local or peer[0] != local[0] or len(ids) != 1
                    or re.fullmatch(rb"[0-9a-f]{32}", ids[0]) is None
                    or not 0 < size <= 65536):
                return None
            rid = ids[0]
            if rid.decode("ascii") not in self._rids:
                return None
            return self._match(interval, revision, local, peer, rid, size)
        return match

    def _match(self, interval, revision, local, peer, rid, size):
        attempt_start = self._clock()
        try:
            raw = self._read()
        except OSError:
            return None
        obtained = self._clock()
        if (type(raw) is not bytes or not 1 <= len(raw) <= 512
                or not attempt_start <= obtained):
            return None
        try:
            start, end = interval
            prefix = b"live19 %s %s %d %d %d %s %d %d %s %d " % (
                self._boot, self._generation, revision, start, end,
                local[0].encode("ascii"), local[1], peer[1], rid, size)
            if self._maintenance_interval() != interval or not raw.startswith(prefix):
                return None
            suffix = re.fullmatch(
                rb"([1-9][0-9]{0,18}) ([a-f0-9]{64})\n", raw[len(prefix):])
            if suffix is None:
                return None
            stamp = int(suffix[1])
            until = stamp + 3_000_000_000
            used = self._clock()
            if not (start <= stamp <= obtained
                    and attempt_start <= obtained <= used < until < end):
                return None
            return (suffix[2], stamp, self._plan), rid
        except (OSError, UnicodeError):
            return None
