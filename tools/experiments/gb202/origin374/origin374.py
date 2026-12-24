# SPDX-License-Identifier: MIT
"""Nonblocking post-truncation observation with bounded event metadata."""
from queue import Full, Queue


class Observer:
    def __init__(self, *, clock_id, generation, queue_limit=32):
        if not clock_id or type(generation) is not int:
            raise ValueError("invalid observer identity")
        if type(queue_limit) is not int or queue_limit <= 0:
            raise ValueError("invalid queue limit")
        self.clock_id = clock_id
        self.generation = generation
        self._queue = Queue(maxsize=queue_limit)
        self._lost_reason = None
        self._step_by_flow = {}
        self._group_by_flow = {}
        self._visible_events = []
        self._next_event_id = 0

    def offer(self, output, *, engine_outputs_timestamp_ns, publish_ns,
              iteration_index, flow, clock_id=None):
        if clock_id is not None and clock_id != self.clock_id:
            self._lost_reason = "clock-mismatch"
            return None
        if self._lost_reason is not None:
            return None
        if getattr(output, "generation", self.generation) != self.generation:
            self._lost_reason = "stale-generation"
            return None
        if (type(engine_outputs_timestamp_ns) is not int or type(publish_ns) is not int
                or engine_outputs_timestamp_ns < 0 or publish_ns < engine_outputs_timestamp_ns
                or (iteration_index is not None
                    and (type(iteration_index) is not int or iteration_index < 0))):
            self._lost_reason = "inconsistent-time"
            return None
        tokens = len(output.new_token_ids)
        step_index = self._step_by_flow.get(flow, 0)
        group_index = self._group_by_flow.get(flow, 0)
        event = dict(event_id=self._next_event_id,
                     generation=self.generation,
                     flow=flow,
                     iteration_index=iteration_index,
                     engine_outputs_timestamp_ns=engine_outputs_timestamp_ns,
                     published_ns=publish_ns,
                     tokens_after_truncation=tokens,
                     kind=("final" if output.finish_reason is not None
                           else "empty" if tokens == 0 else "group"),
                     step_index=step_index,
                     group_index=group_index,
                     first_group=tokens > 0 and group_index == 0,
                     last_step=output.finish_reason is not None,
                     counter_unit="first_token" if output.prefill_stats is not None
                     else "engine_core_output")
        try:
            self._queue.put_nowait(event)
        except Full:
            self._lost_reason = "observation-lost"
            return None
        self._next_event_id += 1
        self._step_by_flow[flow] = step_index + 1
        if tokens > 0:
            self._group_by_flow[flow] = group_index + 1
        return event

    def transmit(self, event, now_ns):
        if self._lost_reason is not None:
            return None
        if event["generation"] != self.generation:
            self._lost_reason = "stale-generation"
            return None
        if type(now_ns) is not int or now_ns < event["published_ns"]:
            self._lost_reason = "inconsistent-time"
            return None
        event["transmit_ns"] = now_ns
        return event

    def visible(self, event, now_ns):
        if event["generation"] != self.generation:
            self._lost_reason = "stale-generation"
            return dict(status="unknown", reason="stale-generation")
        if self._lost_reason is not None:
            return dict(status="unknown", reason=self._lost_reason)
        if (type(now_ns) is not int or "transmit_ns" not in event
                or now_ns < event["transmit_ns"]):
            self._lost_reason = "inconsistent-time"
            return dict(status="unknown", reason="inconsistent-time")
        event["visible_ns"] = now_ns
        self._visible_events.append(event)
        return dict(status="visible", event=event,
                    lag_from_transmit_ns=now_ns - event["transmit_ns"],
                    lag_from_publish_ns=now_ns - event["published_ns"])

    def bounded_result(self):
        if self._lost_reason is not None:
            return dict(status="unknown", reason=self._lost_reason)
        if not self._visible_events:
            return dict(status="unknown", reason="incomplete-coverage")
        for event in self._visible_events:
            if (type(event["iteration_index"]) is not int
                    or event["published_ns"] > event["transmit_ns"]
                    or event["transmit_ns"] > event["visible_ns"]):
                return dict(status="unknown", reason="incomplete-coverage")
        return dict(status="bounded", events=list(self._visible_events))

    def reset(self):
        self.generation += 1
        self._queue = Queue(maxsize=self._queue.maxsize)
        self._lost_reason = None
        self._step_by_flow.clear()
        self._group_by_flow.clear()
        self._visible_events.clear()
        self._next_event_id = 0


def counter_link(event, unit, observer):
    if (unit != "engine_core_output" or event["counter_unit"] != unit
            or event["generation"] != observer.generation
            or not any(candidate is event for candidate in observer._visible_events)):
        return "unknown"
    if observer.bounded_result()["status"] != "bounded":
        return "unknown"
    return "linked"
