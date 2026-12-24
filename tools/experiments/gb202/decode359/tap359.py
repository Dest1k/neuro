# SPDX-License-Identifier: MIT
"""Observe the synthetic client before EOF without changing its delivery checks.

Use a dedicated instance per inherited SOCK_SEQPACKET pair. No request text,
IDs, user data or grants travel in the added frames. Times are CLOCK_BOOTTIME.
"""
import os
import struct

# kind, sequence, timestamp, cumulative completion tokens (-1 if unavailable)
_FRAME = struct.Struct("!cIQi")
_KINDS = (b"S", b"T", b"Z")


class Emitter:
    """Only on the child end. Never block or retry on telemetry backpressure."""
    def __init__(self, channel):
        self.fd = channel.fileno()
        self.sequence = 0

    def __call__(self, kind, stamp, count=None):
        self.sequence += 1
        try:
            if os.get_blocking(self.fd):
                return
            raw = _FRAME.pack(kind, self.sequence, stamp, count if count is not None else -1)
            os.write(self.fd, raw)  # datagram boundary, gaps invalidate the observation
        except (OSError, OverflowError, struct.error):
            return


class Capture:
    """Parent side. Sink must run inline, with revoke also on gateway ingress.

    A sink may spend a proposal only on a fresh T frame. Independent expiry is
    mandatory even if every packet including the final one is lost. No callback
    here may release the gateway's existing request or complete delivery.
    """
    def __init__(self, sink, revoke):
        self.sink = sink
        self.revoke = revoke
        self.sent = None
        self.groups = []
        self.reason = None
        self.sequence = 0
        self.last = 0
        self.closed = False

    def close(self, reason="transport"):
        if not self.closed:
            self.closed = True
            self.reason = reason
            self.revoke()

    def feed(self, raw, now):
        if self.closed:
            return
        if type(raw) is not bytes or len(raw) != _FRAME.size:
            self.close("size")
            return
        kind, seq, stamp, count = _FRAME.unpack(raw)
        if not (type(now) is int and kind in _KINDS and seq == self.sequence + 1
                and 0 < stamp <= now and stamp >= self.last):
            self.close("order")
            return
        self.sequence, self.last = seq, stamp
        if kind == b"Z":
            self.close("finished")
            return
        if kind == b"S":
            if self.sent is not None or count != -1:
                self.close("sent")
                return
            self.sent = stamp
            return
        if self.sent is None or count <= (self.groups[-1][1] if self.groups else 0):
            self.close("progress")
            return
        self.groups.append((stamp, count))
        self.sink(self, now)
