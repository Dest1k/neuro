# SPDX-License-Identifier: MIT
"""Passive single-loop accounting from post-trim steps to formed DELTA outputs.

One instance per isolated run. The caller preassigns one or two local slots.
No inference control, transmission, visibility or counter linkage here.
"""
from collections import deque
from typing import NamedTuple
import math
import time


class Step(NamedTuple):
    slot: int
    step: int
    batch_s: float
    observed_ns: int
    prefilling: bool
    kept: int
    formed: int | None  # None = buffered, zero = an actual empty output
    finished: bool


class Emissions:
    def __init__(self, streams, capacity=32):
        if type(streams) is not int or streams not in (1, 2):
            raise ValueError("one or two synthetic streams required")
        if type(capacity) is not int or capacity < 1:
            raise ValueError("invalid capacity")
        self._pending = deque(maxlen=capacity)
        self._streams = [(0, 0, False, 0.0)] * streams
        self.loss = None

    def record(self, slot, batch_s, prefilling, state, core, output, delta_kind):
        """Snapshot before queue handoff, including steps with no output."""
        if self.loss is not None:
            return
        try:
            if len(self._pending) == self._pending.maxlen:
                self.loss = "overflow"
                return
            if (type(slot) is not int or not 0 <= slot < len(self._streams)
                    or type(batch_s) is not float or not math.isfinite(batch_s)
                    or type(prefilling) is not bool or state.output_kind != delta_kind
                    or state.n != 1 or state.streaming_input or state.parent_req is not None
                    or core.pooling_output is not None or core.error is not None):
                self.loss = "unsupported"
                return
            index, buffered, done, previous = self._streams[slot]
            if done or batch_s < previous or prefilling != (index == 0):
                self.loss = "sequence"
                return
            kept = len(core.new_token_ids)
            formed, finished = None, False
            if output is not None:
                choice, = output.outputs
                formed, finished = len(choice.token_ids), output.finished
                if type(finished) is not bool or formed != buffered + kept:
                    self.loss = "accounting"
                    return
            self._pending.append(Step(slot, index, batch_s, time.monotonic_ns(),
                                      prefilling, kept, formed, finished))
            self._streams[slot] = (index + 1, buffered + kept if formed is None else 0,
                                   finished, batch_s)
        except Exception:
            # A schema change invalidates this capture without interrupting output.
            self.loss = "schema"

    def take(self):
        """Consume once on the same event loop. There is no external event input."""
        return self._pending.popleft() if self._pending else None

    def formation_complete(self):
        return (self.loss is None and not self._pending
                and all(done and not count for _, count, done, _ in self._streams))
