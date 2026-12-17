"""Observe SGLang Prometheus text for inference-first scheduling, without I/O.

Use one collector per server and hold on ValueError. Token counters describe
activity, not latency. Without an ITL measurement active requests stay paused.
"""
from __future__ import annotations

if __package__:
    from .vllm_signals import Labels, Snapshot, Values, _MAX_BYTES, _NAME, _sample
else:
    from vllm_signals import Labels, Snapshot, Values, _MAX_BYTES, _NAME, _sample


_NAMES = {
    "sglang:num_running_reqs": "running",
    "sglang:num_queue_reqs": "queue",
    "sglang:num_grammar_queue_reqs": "grammar",
    "sglang:token_usage": "kv",
    "sglang:realtime_tokens_total": "tokens",
    "sglang:http_requests_active": "http",
    "process_start_time_seconds": "start",
}
_MODES = ("prefill_compute", "decode")
_REPLICA_RANKS = {"tp_rank", "pp_rank", "moe_ep_rank"}


def _parse(text: str) -> Values:
    if not isinstance(text, str) or len(text) > _MAX_BYTES:
        raise ValueError("invalid SGLang metrics document")
    values: Values = {}
    for raw in text.split("\n"):
        line = raw.strip(" \t\r")
        if not line or line.startswith("#"):
            continue
        name = _NAME.match(line)
        if not name:
            raise ValueError("invalid SGLang metrics document")
        key = _NAMES.get(name[0])
        if key is None:
            continue
        try:
            labels, number = _sample(line, name.end())
        except ValueError:
            raise ValueError("invalid SGLang sample") from None
        if key == "tokens":
            mode = dict(labels).get("mode")
            if not mode:
                raise ValueError("missing SGLang token mode")
            if mode not in _MODES:
                continue
            key = mode
            labels = tuple(pair for pair in labels if pair[0] != "mode")
        if key == "http" and not dict(labels).get("method"):
            raise ValueError("missing SGLang HTTP method")
        if key == "kv" and number > 1:
            raise ValueError("invalid SGLang cache fraction")
        if key not in ("kv", "start") and (not number.is_integer() or number >= 2**53):
            raise ValueError("invalid SGLang count")
        samples = values.setdefault(key, {})
        if labels in samples:
            raise ValueError("duplicate SGLang series")
        samples[labels] = number
    if not {"running", "queue", "grammar", "kv", *_MODES} <= values.keys():
        raise ValueError("incomplete SGLang metrics")
    ranks = values["running"].keys()
    if any(v.keys() != ranks for k, v in values.items() if k not in ("http", "start")):
        raise ValueError("inconsistent SGLang rank labels")
    if len({tuple(k for k, _ in labels) for labels in ranks}) != 1:
        raise ValueError("mixed aggregate and per-rank SGLang metrics")
    return values


def _requests(counts: dict[Labels, float]) -> int:
    # TP, PP and expert ranks can report the same request. Retain the peak
    # across those replicas but keep different models and DP groups separate.
    peak = {}
    for labels, count in counts.items():
        engine = tuple(pair for pair in labels if pair[0] not in _REPLICA_RANKS)
        peak[engine] = max(peak.get(engine, 0), int(count))
    return sum(peak.values())


class Collector:
    """Return a vLLM-compatible snapshot, invalidating a counter reset interval."""

    def __init__(self) -> None:
        self._previous: Values | None = None

    def observe(self, metrics_text: str) -> Snapshot:
        current = _parse(metrics_text)
        before = self._previous or current
        self._previous = current
        if (current["running"].keys() != before["running"].keys()
                or current.get("start") != before.get("start")
                or any(count < before[mode][rank] for mode in _MODES
                       for rank, count in current[mode].items())):
            raise ValueError("SGLang counters or ranks changed")

        # Request labels can appear dynamically. Ignore GET /health and the
        # metrics scrape itself. POSTs may already overlap scheduler gauges.
        posts = sum(int(count) for labels, count in current.get("http", {}).items()
                    if dict(labels)["method"].upper() == "POST")
        return Snapshot(
            running=max(posts, _requests(current["running"])),
            waiting=_requests(current["queue"]) + _requests(current["grammar"]),
            kv_fraction=max(current["kv"].values()),
            ttft_ms=None,
            itl_ms=None,
            prefill=current["prefill_compute"] != before["prefill_compute"],
            decoding=current["decode"] != before["decode"],
        )
