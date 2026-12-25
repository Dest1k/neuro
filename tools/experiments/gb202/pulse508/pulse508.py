# SPDX-License-Identifier: MIT
"""Minimal tap359.Capture.sink to EngineFeed and publish359.Publisher link."""
from dataclasses import replace

from probe359 import Snapshot


class TapPulse:
    """Bind one existing publisher/feed pair. Observation and clock facts are external."""

    def __init__(self, publisher, feed, observe, stream, plan, *,
                 max_clock_error_ns=5_000_000):
        if type(max_clock_error_ns) is not int or max_clock_error_ns <= 0:
            raise ValueError("invalid clock error bound")
        self.publisher = publisher
        self.feed = feed
        self.observe = observe
        self.stream = stream
        self.plan = plan
        self.max_clock_error_ns = max_clock_error_ns
        self.offset = None

    def _clock_offset(self, bracket):
        before, monotonic, after = bracket
        if not (all(type(value) is int and value > 0
                    for value in (before, monotonic, after))
                and before <= monotonic <= after
                and after - before <= self.max_clock_error_ns):
            raise ValueError("invalid clock bracket")
        low, high = monotonic - after, monotonic - before
        if self.offset is not None:
            low = max(low, self.offset[0])
            high = min(high, self.offset[1])
        if low > high:
            raise ValueError("clock domain changed")
        self.offset = (low, high)
        return high

    def sink(self, capture, _now):
        try:
            first_boot, _ = capture.groups[0]
            last_boot, _ = capture.groups[-1]
            result, received_ns, pressure_clear, prepared, warm, gateway, safety, bracket = \
                self.observe()
            upper_offset = self._clock_offset(bracket)
            if result.error is not None:
                return self.publisher.revoke()
            if type(received_ns) is not int or received_ns <= 0 or type(pressure_clear) is not bool:
                return self.publisher.revoke()
            engine = self.feed.adapt(
                result, received_ns=received_ns, pressure_clear=pressure_clear)
            if engine is None:
                if result.snapshot is not None and result.snapshot.kind == "snapshot":
                    return self.publisher.revoke()
                return None
            if pressure_clear is not True:
                return self.publisher.revoke()
            if engine.generation_requests == 0 and engine.generation_tokens == 0:
                return None
            if not (engine.generation == self.plan.engine_generation
                    and engine.running == engine.generation_requests == len(self.plan.rids)
                    and engine.generation_tokens > 0 and engine.waiting == 0
                    and engine.ctx_requests == 0 and engine.ctx_tokens == 0
                    and engine.is_dummy is False and engine.kv_permille < 950):
                return self.publisher.revoke()
            first = first_boot + upper_offset
            last = last_boot + upper_offset
            if not (0 < first <= last <= self.stream.at_ns
                    and first < min(gateway.at_ns, engine.at_ns)):
                return self.publisher.revoke()
            stream = replace(
                self.stream, first_text_ns=first, last_text_ns=last,
                worst_gap_ns=last - first,
            )
            sample = Snapshot(gateway, engine, safety, (stream,))
        except Exception:
            return self.publisher.revoke()
        return self.publisher.publish(sample, prepared, warm)
