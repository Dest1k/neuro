# SPDX-License-Identifier: MIT
"""One optional nonblocking aggregate emission per scheduler update."""
import json


class DatagramSink409:
    def __init__(self, channel):
        self.channel = channel
        self.channel.setblocking(False)

    def __call__(self, record):
        payload = json.dumps(record, sort_keys=True, separators=(",", ":"),
                             ensure_ascii=True, allow_nan=False).encode("ascii")
        if len(payload) > 2048:
            raise ValueError("aggregate is too large")
        return self.channel.send(payload)


def _phase(details):
    if details.is_dummy:
        return "dummy"
    ctx = details.num_ctx_requests or details.num_ctx_tokens
    gen = details.num_generation_requests or details.num_generation_tokens
    if ctx:
        return "mixed" if gen else "prefill"
    return "decode" if details.num_generation_requests and details.num_generation_tokens else "unknown"


def _record(outputs, generation):
    if not isinstance(outputs, dict) or not outputs:
        return None
    output = next(iter(outputs.values()))
    stats = output.scheduler_stats
    if stats is None or stats.iteration_details is None:
        return None
    details = stats.iteration_details
    return {
        "schema": "emit409.v1",
        "generation": generation,
        "engine_index": output.engine_index,
        "iteration_index": details.iteration_index,
        "iteration_boottime_ns": getattr(details, "iteration_boottime_ns", None),
        "phase": _phase(details),
        "running": stats.num_running_reqs,
        "waiting": stats.num_waiting_reqs,
        "kv_ppm": round(stats.kv_cache_usage * 1_000_000),
        "ctx_requests": details.num_ctx_requests,
        "ctx_tokens": details.num_ctx_tokens,
        "generation_requests": details.num_generation_requests,
        "generation_tokens": details.num_generation_tokens,
        "is_dummy": int(details.is_dummy),
    }


class EnginePhaseEmitter409:
    def __init__(self, sink, *, generation, enabled=True):
        if type(generation) is not int or generation <= 0:
            raise ValueError("invalid generation")
        self.sink = sink
        self.generation = generation
        self.enabled = enabled
        self.failed = False

    def emit(self, outputs):
        if not self.enabled or self.failed:
            return False
        try:
            record = _record(outputs, self.generation)
            if record is None:
                return False
            if self.sink(record) is False:
                raise OSError("aggregate receiver refused")
            return True
        except Exception:
            self.failed = True
            return False
