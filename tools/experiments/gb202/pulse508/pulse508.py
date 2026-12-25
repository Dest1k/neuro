# SPDX-License-Identifier: MIT
"""Minimal tap359.Capture.sink to EngineFeed and publish359.Publisher link."""
from dataclasses import replace

from probe359 import Snapshot


class TapPulse:
    """Bind one publisher/feed pair. Observation, failure and clock facts are external."""

    def __init__(self, publisher, feed, observe, plan, *, on_error,
                 max_clock_error_ns=5_000_000):
        if type(max_clock_error_ns) is not int or max_clock_error_ns <= 0:
            raise ValueError("invalid clock error bound")
        self.publisher = publisher
        self.feed = feed
        self.observe = observe
        self.plan = plan
        self.on_error = on_error
        self.max_clock_error_ns = max_clock_error_ns
        self.offset = None
        self.proposal = None
        self.failure = None

    def _error(self, stage):
        self.failure = stage
        try:
            self.on_error(stage)
        except Exception:
            pass

    def _revoke(self):
        try:
            return self.publisher.revoke()
        except Exception:
            self._error("revoke")
            return None

    def _clock_offsets(self, bracket):
        before, monotonic, after = bracket
        if not (all(type(value) is int and value > 0
                    for value in (before, monotonic, after))
                and before <= after and after - before <= self.max_clock_error_ns):
            raise ValueError("invalid clock bracket")
        low, high = monotonic - after, monotonic - before
        if self.offset is not None:
            low = max(low, self.offset[0])
            high = min(high, self.offset[1])
        if low > high:
            raise ValueError("clock domain changed")
        self.offset = (low, high)
        return low, high

    def sink(self, capture, _now):
        try:
            groups = capture.groups
            first_boot = groups[0][0]
            last_boot = groups[-1][0]
            result, received_ns, pressure_clear, prepared, warm, gateway, safety, stream, bracket = \
                self.observe()
            lower, upper = self._clock_offsets(bracket)
            if result.error is not None:
                return self._revoke()
            if type(received_ns) is not int or received_ns <= 0 or type(pressure_clear) is not bool:
                return self._revoke()
            engine = self.feed.adapt(
                result, received_ns=received_ns, pressure_clear=pressure_clear)
            if engine is None:
                if self.proposal is not None:
                    return self._revoke()
                if result.snapshot is not None and result.snapshot.kind == "snapshot":
                    return self._revoke()
                return None
            if pressure_clear is not True:
                return self._revoke()
            if engine.generation_requests == 0 and engine.generation_tokens == 0:
                return None
            if not (engine.generation == self.plan.engine_generation
                    and engine.running == engine.generation_requests == len(self.plan.rids)
                    and engine.generation_tokens > 0 and engine.waiting == 0
                    and engine.ctx_requests == 0 and engine.ctx_tokens == 0
                    and engine.is_dummy is False and engine.kv_permille < 950):
                return self._revoke()
            if self.proposal is not None:
                return self.proposal
            first = first_boot + upper
            last_upper = last_boot + upper
            last = last_boot + lower
            worst_gap = max([0] + [right[0] - left[0]
                                   for left, right in zip(groups, groups[1:])])
            if not (0 < first <= last and last_upper <= stream.at_ns
                    and stream.progress_by_ns >= stream.at_ns
                    and first < min(gateway.at_ns, engine.at_ns)):
                return self._revoke()
            stream = replace(
                stream, first_text_ns=first, last_text_ns=last,
                worst_gap_ns=worst_gap,
            )
            sample = Snapshot(gateway, engine, safety, (stream,))
        except Exception:
            return self._revoke()
        try:
            proposal = self.publisher.publish(sample, prepared, warm)
        except Exception:
            self._error("publish")
            return self._revoke()
        self.proposal = proposal
        return proposal
