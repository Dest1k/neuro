"""Offline phase-epoch model for the final GPU0 series. Never grants access."""


RESPONSE_NS = 850_000_000
FRESH_NS = 250_000_000
CALL_COUNT = 25


class PhaseBoundary:
    def __init__(self):
        self.released = None
        self.accepted = None
        self.failed = False

    def _fail(self, reason):
        self.failed = True
        raise ValueError(reason)

    def check_response(self, now, last_response):
        if self.failed:
            raise ValueError("terminal failure")
        if (type(now) is not int or type(last_response) is not int
                or not 0 <= last_response <= now):
            self._fail("clock")
        if self.released is not None and now < self.released:
            self._fail("clock")
        limit = RESPONSE_NS if self.released is None else FRESH_NS
        baseline = last_response if self.released is None else max(last_response, self.released)
        if now - baseline > limit:
            self._fail("unresponsive observer")

    def confirm_release(self, at):
        if self.failed:
            raise ValueError("terminal failure")
        if type(at) is not int or at < 0 or self.released is not None:
            self._fail("invalid release")
        self.released = at
        self.accepted = None

    def authorize(self, start, end, calls):
        if self.failed:
            raise ValueError("terminal failure")
        if type(start) is not int or type(end) is not int:
            self._fail("clock")
        if self.released is None or start < self.released:
            return False
        self.failed = True
        if not 0 <= start < end:
            raise ValueError("clock")
        if end - start > FRESH_NS:
            raise ValueError("cycle")
        baseline = self.released if self.accepted is None else self.accepted[0]
        if end - baseline > FRESH_NS:
            raise ValueError("freshness")
        if self.accepted is not None and start <= self.accepted[1]:
            raise ValueError("overlap")
        if type(calls) is not list or len(calls) != CALL_COUNT:
            raise ValueError("incomplete")
        for pair in calls:
            if (type(pair) is not tuple or len(pair) != 2
                    or not all(type(value) is int for value in pair)):
                raise ValueError("incomplete")
            lo, hi = pair
            if not start <= lo < hi <= end:
                raise ValueError("incomplete")
        self.accepted = start, end
        self.failed = False
        return True
