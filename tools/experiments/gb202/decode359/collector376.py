# SPDX-License-Identifier: MIT
"""Isolated observer for the r43 single-choice DELTA collector.

The native collector owns every value and exception. One event-loop reader
per instance. Observe dequeue only, without inferring yield or visibility.
"""
from typing import NamedTuple


class Span(NamedTuple):
    first: int
    last: int
    tokens: int
    finished: bool
    first_put_ns: int | None
    last_put_ns: int | None
    read_ns: int | None


def _counts(packet):
    choice, = packet.outputs
    if choice.index != 0 or type(packet.finished) is not bool:
        raise ValueError("expected one DELTA choice")
    return len(choice.token_ids), packet.finished


def observed_collector(native, stream_finished, *, max_pending=32, clock_ns=None):
    """Replay with counts only by default. Opt into timestamps for diagnosis."""
    if type(max_pending) is not int or max_pending <= 0:
        raise ValueError("invalid pending limit")

    class Observed(native):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.loss = None if self.aggregate else "non-delta"
            self._last_span = None
            self._first = self._next = self._tokens = 0
            self._terminal = False
            self._previous_ns = 0

        def _stamp(self):
            now = clock_ns()
            if type(now) is not int or now < self._previous_ns:
                self.loss = "clock-order"
                raise ValueError("invalid collector clock")
            self._previous_ns = now
            return now

        @property
        def last_span(self):
            return self._last_span if self.loss is None else None

        def put(self, output):
            try:
                super().put(output)
            except BaseException:
                self.loss = self.loss or "put-failed"
                raise
            if self.loss:
                return
            try:
                if output is stream_finished or isinstance(output, BaseException):
                    self.loss = "interrupted"
                elif self._terminal:
                    self.loss = "after-final"
                elif self._next - self._first >= max_pending:
                    self.loss = "overflow"
                else:
                    count, self._terminal = _counts(output)
                    self._last_ns = self._stamp() if clock_ns is not None else None
                    if self._first == self._next:
                        self._start_ns = self._last_ns
                    self._tokens += count
                    self._next += 1
            except Exception:
                self.loss = self.loss or "put-schema"

        def _observed(self, packet):
            if packet is None or self.loss:
                return packet
            try:
                if (packet is stream_finished or self._first == self._next
                        or _counts(packet) != (self._tokens, self._terminal)):
                    self.loss = "mismatch"
                else:
                    read_ns = self._stamp() if clock_ns is not None else None
                    self._last_span = Span(self._first, self._next - 1, self._tokens,
                                           self._terminal, self._start_ns, self._last_ns, read_ns)
                    self._first, self._tokens = self._next, 0
            except Exception:
                self.loss = self.loss or "read-schema"
            return packet

        def get_nowait(self):
            try:
                packet = super().get_nowait()
            except BaseException:
                self.loss = self.loss or "read-failed"
                raise
            return self._observed(packet)

        async def get(self):
            try:
                packet = await super().get()
            except BaseException:
                self.loss = self.loss or "read-failed"
                raise
            return self._observed(packet)

        def close(self):
            if not self.dequeue_complete():
                self.loss = self.loss or "incomplete"
            super().close()

        def dequeue_complete(self):
            return (self.loss is None and self._terminal and self._first == self._next
                    and self.last_span is not None and self.last_span.finished)

    return Observed
