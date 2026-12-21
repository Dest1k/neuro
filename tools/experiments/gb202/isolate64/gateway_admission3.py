"""Serialized, process-local request accounting. No request or identity data."""


class Admission:
    """All methods run synchronously in the gateway event loop."""

    def __init__(self):
        self.live = set()
        self.admitted = self.completed = self.unknown = self.refused = 0
        self.interval = None
        self.revision = 0

    def observe(self, interval):
        if interval != self.interval:
            self.interval = interval
            self.revision += 1

    def decide(self, decision):
        interval, refusal = decision()
        if (interval is None) != (refusal is None):
            raise ValueError("inconsistent maintenance decision")
        self.observe(interval)
        if refusal is not None:
            self.refused += 1
            return None, refusal
        token = object()
        self.live.add(token)
        self.admitted += 1
        return token, None

    def finish(self, token, complete):
        self.live.remove(token)
        if complete is True:
            self.completed += 1
        else:
            self.unknown += 1

    def snapshot(self, interval, pending):
        self.observe(interval)
        if self.admitted != self.completed + self.unknown + len(self.live):
            raise RuntimeError("request accounting")
        return {
            "interval": self.interval,
            "revision": self.revision,
            "admitted": self.admitted,
            "active": len(self.live),
            "completed": self.completed,
            "unknown": self.unknown,
            "refused": self.refused,
            "pending": pending,
        }
