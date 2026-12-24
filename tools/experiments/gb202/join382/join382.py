# SPDX-License-Identifier: MIT
"""Assemble two Capture views into one single-use Probe assessment. No I/O."""
from threading import Lock


class JoinCoordinator:
    def __init__(self, *, probe, captures, gateway, engine, safety, specs,
                 snapshot_type, stream_type):
        self.probe = probe
        self.captures = tuple(captures)
        self.specs = tuple(specs)
        if len(self.captures) != 2 or len(self.specs) != 2:
            raise ValueError("expected two captures and two stream specifications")
        if self.captures[0] is self.captures[1]:
            raise ValueError("captures must be distinct")
        self.gateway = gateway
        self.engine = engine
        self.safety = safety
        self.snapshot_type = snapshot_type
        self.stream_type = stream_type
        self._closed = False
        self._lock = Lock()

    @staticmethod
    def _unknown(reason):
        return {"status": "unknown", "reason": reason}

    def _revoke_unknown(self, reason):
        self.probe.revoke()
        return self._unknown(reason)

    def _stream(self, capture, spec, now):
        groups = capture.groups
        worst_gap_ns = max(
            (current[0] - previous[0]
             for previous, current in zip(groups, groups[1:])),
            default=0,
        )
        return self.stream_type(
            at_ns=now,
            expires_ns=spec["expires_ns"],
            rid=spec["rid"],
            request_ns=spec["request_ns"],
            body_sent_ns=spec["body_sent_ns"],
            first_text_ns=groups[0][0],
            last_text_ns=groups[-1][0],
            worst_gap_ns=worst_gap_ns,
            progress_by_ns=spec["progress_by_ns"],
            active=spec["active"],
        )

    def assess_once(self, now):
        with self._lock:
            if self._closed:
                return self._unknown("spent")
            self._closed = True
            try:
                for capture in self.captures:
                    if capture.closed:
                        return self._revoke_unknown(capture.reason or "closed")
                if any(not capture.groups for capture in self.captures):
                    return self._revoke_unknown("incomplete-content")
                expiries = [source.expires_ns
                            for source in (self.gateway, self.engine, self.safety)]
                expiries.extend(spec["expires_ns"] for spec in self.specs)
                if (type(now) is int
                        and any(type(expiry) is int and expiry <= now
                                for expiry in expiries)):
                    return self._revoke_unknown("expired")
                streams = tuple(
                    self._stream(capture, spec, now)
                    for capture, spec in zip(self.captures, self.specs)
                )
                snapshot = self.snapshot_type(
                    gateway=self.gateway,
                    engine=self.engine,
                    safety=self.safety,
                    streams=streams,
                )
                return self.probe.decide(now, snapshot)
            except Exception:
                self.probe.revoke()
                raise

    def _revoke(self):
        with self._lock:
            self._closed = True
            return self.probe.revoke()

    def demand(self):
        return self._revoke()

    def close(self):
        return self._revoke()
