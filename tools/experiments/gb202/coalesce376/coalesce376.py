# SPDX-License-Identifier: MIT
"""Bounded metadata around the actual nonblocking RequestOutputCollector."""


class CoalescedObserver:
    def __init__(self, *, collector_factory, clock_id, generation, max_pending=32):
        if not clock_id or type(generation) is not int:
            raise ValueError("invalid observer identity")
        if type(max_pending) is not int or max_pending <= 0:
            raise ValueError("invalid pending limit")
        self.clock_id = clock_id
        self.generation = generation
        self.max_pending = max_pending
        self._factory = collector_factory
        self._collector = collector_factory()
        self._pending = None
        self._next_ordinal = 0
        self._lost_reason = None
        self._visible_count = 0
        self._visible_tokens = 0
        self._last_visible_event = None
        self._seen_nonempty = False

    def offer(self, output, *, iteration_index, step_index=None, clock_id=None):
        if clock_id is not None and clock_id != self.clock_id:
            self._lost_reason = "clock-mismatch"
            return None
        if self._lost_reason is not None:
            return None
        if output.generation != self.generation:
            self._lost_reason = "stale-generation"
            return None
        if type(iteration_index) is not int or iteration_index < 0:
            self._lost_reason = "incomplete-coverage"
            return None
        if step_index is not None and step_index != self._next_ordinal:
            self._lost_reason = "desync"
            return None
        if self._pending is None:
            self._pending = dict(generation=self.generation,
                                 first_ordinal=self._next_ordinal,
                                 last_ordinal=self._next_ordinal,
                                 tokens_after_truncation=0,
                                 merged_count=0,
                                 first_group=False,
                                 last_step=False,
                                 iteration_index=iteration_index,
                                 complete_iteration=True)
        elif self._pending["merged_count"] >= self.max_pending:
            self._lost_reason = "observation-lost"
            return None
        try:
            self._collector.put(output)
        except BaseException:
            self._lost_reason = "collector-error"
            raise
        tokens = len(output.new_token_ids)
        self._pending["tokens_after_truncation"] += tokens
        self._pending["merged_count"] += 1
        self._pending["last_ordinal"] = self._next_ordinal
        self._pending["last_step"] |= output.finished
        self._pending["iteration_index"] = iteration_index
        self._pending["complete_iteration"] &= iteration_index is not None
        if tokens > 0 and not self._seen_nonempty:
            self._pending["first_group"] = True
            self._seen_nonempty = True
        self._next_ordinal += 1
        return dict(status="accepted", ordinal=self._next_ordinal - 1)

    def drain(self, now_ns):
        if type(now_ns) is not int:
            self._lost_reason = "inconsistent-time"
            return None
        try:
            output = self._collector.get_nowait()
        except BaseException:
            self._lost_reason = "collector-error"
            raise
        if output is None:
            return None
        if self._pending is None:
            self._lost_reason = "desync"
            return None
        pending = self._pending
        if len(output.new_token_ids) != pending["tokens_after_truncation"]:
            self._lost_reason = "token-mismatch"
            return None
        if bool(output.finished) != pending["last_step"]:
            self._lost_reason = "final-mismatch"
            return None
        tokens = pending["tokens_after_truncation"]
        event = dict(pending,
                     drained_ns=now_ns,
                     kind=("final" if pending["last_step"]
                           else "empty" if tokens == 0 else "group"),
                     generator_delivery=True,
                     client_visibility="not-proven")
        self._pending = None
        return event

    def visible(self, event, now_ns):
        if event["generation"] != self.generation:
            self._lost_reason = "stale-generation"
            return dict(status="unknown", reason="stale-generation")
        if self._lost_reason is not None:
            return dict(status="unknown", reason=self._lost_reason)
        if type(now_ns) is not int or now_ns < event["drained_ns"]:
            self._lost_reason = "inconsistent-time"
            return dict(status="unknown", reason="inconsistent-time")
        event["visible_ns"] = now_ns
        event["client_visibility"] = "visible"
        event["sse_proven"] = False
        self._visible_count += event["merged_count"]
        self._visible_tokens += event["tokens_after_truncation"]
        self._last_visible_event = event
        return dict(status="visible", event=event,
                    lag_from_transmit_ns=now_ns - event["drained_ns"],
                    sse_proven=False)

    def bounded_result(self):
        if self._lost_reason is not None:
            return dict(status="unknown", reason=self._lost_reason)
        if self._visible_count == 0 or self._last_visible_event is None:
            return dict(status="unknown", reason="incomplete-coverage")
        if (type(self._last_visible_event["iteration_index"]) is not int
                or not self._last_visible_event["complete_iteration"]):
            return dict(status="unknown", reason="incomplete-coverage")
        return dict(status="bounded",
                    visible_count=self._visible_count,
                    visible_tokens=self._visible_tokens,
                    last_event=self._last_visible_event)

    def close(self):
        self._collector.close()
        if self._pending is not None:
            self._lost_reason = "pending-not-drained"

    def reset(self):
        self.generation += 1
        self._collector.close()
        self._collector = self._factory()
        self._pending = None
        self._next_ordinal = 0
        self._lost_reason = None
        self._visible_count = 0
        self._visible_tokens = 0
        self._last_visible_event = None
        self._seen_nonempty = False
