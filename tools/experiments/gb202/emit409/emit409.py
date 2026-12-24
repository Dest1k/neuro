# SPDX-License-Identifier: MIT
"""One optional nonblocking aggregate emission per scheduler update."""
import json
import socket


class DatagramSink409:
    def __init__(self, channel):
        if channel.type != socket.SOCK_DGRAM:
            raise ValueError("expected a datagram socket")
        self.channel = channel
        self.channel.setblocking(False)

    def __call__(self, record):
        payload = json.dumps(record, sort_keys=True, separators=(",", ":"),
                             ensure_ascii=True, allow_nan=False).encode("ascii")
        if len(payload) > 2048:
            raise ValueError("aggregate is too large")
        sent = self.channel.send(payload)
        if sent != len(payload):
            raise OSError("incomplete datagram")
        return sent


def _phase(details):
    if details.is_dummy:
        return "dummy"
    ctx = details.num_ctx_requests or details.num_ctx_tokens
    gen = details.num_generation_requests or details.num_generation_tokens
    if ctx:
        return "mixed" if gen else "prefill"
    return "decode" if details.num_generation_requests and details.num_generation_tokens else "unknown"


def _record(outputs, generation, engine_index):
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
        "engine_index": engine_index,
        "iteration_index": details.iteration_index,
        "iteration_boottime_ns": getattr(details, "iteration_boottime_ns", None),
        "phase": _phase(details),
        "running": stats.num_running_reqs,
        "waiting": stats.num_waiting_reqs,
        "skipped_waiting": getattr(stats, "num_skipped_waiting_reqs", None),
        "kv_ppm": round(stats.kv_cache_usage * 1_000_000),
        "ctx_requests": details.num_ctx_requests,
        "ctx_tokens": details.num_ctx_tokens,
        "generation_requests": details.num_generation_requests,
        "generation_tokens": details.num_generation_tokens,
        "is_dummy": int(details.is_dummy),
    }


class EnginePhaseEmitter409:
    def __init__(self, sink, *, generation, engine_index, enabled=True):
        if type(generation) is not int or generation <= 0:
            raise ValueError("invalid generation")
        if type(engine_index) is not int or engine_index < 0:
            raise ValueError("invalid engine index")
        self.sink = sink
        self.generation = generation
        self.engine_index = engine_index
        self.enabled = enabled
        self.failed = False

    def emit(self, outputs):
        if not self.enabled or self.failed:
            return False
        try:
            record = _record(outputs, self.generation, self.engine_index)
            if record is None:
                return False
            if self.sink(record) is False:
                raise OSError("aggregate receiver refused")
            return True
        except Exception:
            self.failed = True
            return False
