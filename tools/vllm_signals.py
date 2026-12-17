"""Read the raw vLLM Prometheus endpoint. Never turn a failed scrape into idle.

One Collector per endpoint. On ValueError keep the GPU available for inference.
The first valid sample only establishes counter baselines. Gauges are current.
"""
from __future__ import annotations

from contextlib import closing
from dataclasses import dataclass
import http.client
import ipaddress
import math
import re
import socket
import ssl
import threading
import time
from urllib.parse import urlsplit


_MAX_BYTES = 2 * 1024 * 1024


def _read(url: str, timeout: float, allow_remote: bool, bearer: str | None) -> str:
    if (not isinstance(url, str) or len(url) > 4096 or not url.isascii()
            or any(ord(c) <= 32 or ord(c) == 127 for c in url)
            or any(c in url for c in "\\?#@")
            or type(timeout) not in (int, float) or not math.isfinite(timeout) or timeout <= 0):
        raise ValueError
    endpoint = urlsplit(url)
    tls = endpoint.scheme == "https"
    host = endpoint.hostname
    if not host or endpoint.scheme not in ("http", "https") or "%" in host:
        raise ValueError
    # No resolver, environment proxy, URL credentials, or redirect handler.
    address = ipaddress.ip_address("127.0.0.1" if host == "localhost" else host)
    authority = f"[{host}]" if address.version == 6 else host
    if endpoint.port is not None:
        authority += f":{endpoint.port}"
    if (endpoint.netloc.lower() != authority or endpoint.port == 0
            or (not address.is_loopback and allow_remote is not True)):
        raise ValueError
    auth = {}
    if bearer is not None:
        if ((not address.is_loopback and not tls) or not isinstance(bearer, str)
                or not re.fullmatch(r"[!-~]{1,4096}", bearer)):
            raise ValueError
        auth["Authorization"] = "Bearer " + bearer
    port = endpoint.port or (443 if tls else 80)
    deadline = time.monotonic() + timeout

    def remaining() -> float:
        seconds = deadline - time.monotonic()
        if seconds <= 0:
            raise TimeoutError
        return seconds

    with closing(http.client.HTTPConnection(host, port)) as conn:
        conn.auto_open = False
        conn.set_debuglevel(0)
        conn.sock = socket.socket(socket.AF_INET6 if address.version == 6 else socket.AF_INET, socket.SOCK_STREAM)
        conn.sock.settimeout(remaining())
        conn.sock.connect((str(address), port))
        if tls:
            context = ssl.create_default_context()
            conn.sock.settimeout(remaining())
            conn.sock = context.wrap_socket(conn.sock, server_hostname=host)
        sock = conn.sock
        sock.settimeout(remaining())

        # HTTP headers and chunks can arrive one byte at a time. A per-recv
        # timeout alone would let that defer inference protection indefinitely.
        def interrupt() -> None:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

        timer = threading.Timer(remaining(), interrupt)
        timer.start()
        try:
            conn.request("GET", endpoint.path or "/", headers={
                **auth, "Host": authority, "Accept": "text/plain; version=0.0.4",
                "Accept-Encoding": "identity", "Connection": "close",
            })
            with conn.getresponse() as response:
                length = response.getheader("Content-Length")
                transfer = response.getheader("Transfer-Encoding", "").lower()
                if (response.status != 200 or response.getheader("Content-Encoding", "identity").lower() != "identity"
                        or transfer not in ("", "chunked")
                        or (length is not None and (transfer or not length.isdecimal() or int(length) > _MAX_BYTES))):
                    raise ValueError
                raw = response.read(_MAX_BYTES + 1)
                if (len(raw) > _MAX_BYTES or not raw.endswith(b"\n")
                        or (length is not None and len(raw) != int(length))):
                    raise ValueError
                remaining()
                return raw.decode("utf-8")
        finally:
            timer.cancel()
            timer.join()


def read_metrics(url: str, timeout: float, *, allow_remote: bool = False, bearer: str | None = None) -> str:
    """GET a bounded plain-text scrape from localhost or a literal IP.

    Non-loopback IPs require explicit opt-in. TLS verifies the original host.
    Failures do not disclose the URL, response body, or exception details.
    """
    try:
        return _read(url, timeout, allow_remote, bearer)
    except (OSError, ValueError, OverflowError, http.client.HTTPException):
        raise ValueError("vLLM metrics unavailable or invalid") from None


@dataclass(frozen=True)
class Snapshot:
    running: int
    waiting: int
    kv_fraction: float | None
    ttft_ms: float | None
    itl_ms: float | None
    prefill: bool
    decoding: bool


_NAMES = {
    "num_requests_running": "running",
    "num_requests_waiting": "waiting",
    "num_requests_swapped": "swapped",
    "prompt_tokens_total": "prompt",
    "prompt_tokens": "prompt",
    "generation_tokens_total": "generation",
    "generation_tokens": "generation",
    "kv_cache_usage_perc": "kv",
    "gpu_cache_usage_perc": "kv",
}
for _name, _key in (("time_to_first_token_seconds", "ttft"),
                    ("inter_token_latency_seconds", "itl"),
                    ("time_per_output_token_seconds", "itl")):
    for _suffix in ("_count", "_sum"):
        _NAMES[_name + _suffix] = _key + _suffix

_NAME = re.compile(r"[a-zA-Z_:][a-zA-Z0-9_:]*")
_LABEL = re.compile(r'[ \t]*([a-zA-Z_][a-zA-Z0-9_]*)[ \t]*=[ \t]*"((?:[^"\\]|\\[n"\\])*)"[ \t]*')
_NUMBER = re.compile(r"[ \t]+([+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?)")
Labels = tuple[tuple[str, str], ...]
Values = dict[str, dict[Labels, float]]


def _sample(line: str, offset: int) -> tuple[Labels, float]:
    labels = {}
    if line.startswith("{", offset):
        offset += 1
        while not line.startswith("}", offset):
            match = _LABEL.match(line, offset)
            if not match or match[1] in labels:
                raise ValueError("invalid or duplicate metric label")
            # Valid escapes have a unique encoding; retain those bytes as identity.
            labels[match[1]] = match[2]
            offset = match.end()
            if line.startswith(",", offset):
                offset += 1
            elif not line.startswith("}", offset):
                raise ValueError("invalid metric labels")
        offset += 1
    match = _NUMBER.fullmatch(line, offset)
    if not match:
        raise ValueError("invalid vLLM sample")
    number = float(match[1])
    if not math.isfinite(number) or number < 0:
        raise ValueError("invalid vLLM value")
    return tuple(sorted(labels.items())), number


def _parse(text: str) -> Values:
    if not isinstance(text, str) or len(text) > _MAX_BYTES:
        raise ValueError("invalid vLLM metrics document")
    values: Values = {}
    for raw in text.split("\n"):
        line = raw.strip(" \r\t")
        if not line or line.startswith("#"):
            continue
        name = _NAME.match(line)
        if not name:
            raise ValueError("invalid metrics document")
        if name[0] == "process_start_time_seconds":
            key = "start"
        elif name[0].startswith(("vllm:", "vllm_")):
            key = _NAMES.get(name[0][5:])
        else:
            continue
        if key is None:
            continue
        labels, value = _sample(line, name.end())
        series = values.setdefault(key, {})
        if labels in series:
            raise ValueError("duplicate vLLM series")
        if key == "kv" and value > 1:
            raise ValueError("invalid KV cache fraction")
        if key not in ("start", "kv") and not key.endswith("_sum"):
            if not value.is_integer() or value >= 2**53:
                raise ValueError("invalid vLLM count")
        series[labels] = value

    if not {"running", "waiting", "prompt", "generation"} <= values.keys():
        raise ValueError("incomplete vLLM scheduler or token metrics")
    engines = values["running"].keys()
    if any(samples.keys() != engines for key, samples in values.items() if key != "start"):
        raise ValueError("inconsistent vLLM engine labels")
    if len({tuple(k for k, _ in labels) for labels in engines}) != 1:
        raise ValueError("mixed aggregate and per-engine series")
    for metric in ("ttft", "itl"):
        counts = values.get(metric + "_count")
        sums = values.get(metric + "_sum")
        if (counts is None) != (sums is None):
            raise ValueError("incomplete vLLM histogram")
        if counts and any(counts[e] == 0 and sums[e] != 0 for e in engines):
            raise ValueError("inconsistent vLLM histogram")
    return values


def _mean_ms(current: Values, before: Values, metric: str) -> float | None:
    count = 0
    seconds = 0.0
    for engine, value in current.get(metric + "_count", {}).items():
        n = value - before[metric + "_count"][engine]
        elapsed = current[metric + "_sum"][engine] - before[metric + "_sum"][engine]
        if n == 0 and elapsed != 0:
            raise ValueError("histogram sum changed without samples")
        count += int(n)
        seconds += elapsed
    if not count:
        return None
    ms = seconds / count * 1000
    if not math.isfinite(ms):
        raise ValueError("invalid histogram delta")
    return ms


class Collector:
    """Aggregate engines by summing request counts and taking peak KV usage.

    A counter reset or changed exporter layout invalidates one interval. Keep
    the complete new baseline so the next valid scrape can resume tracking.
    """

    def __init__(self) -> None:
        self._previous: Values | None = None

    def observe(self, text: str) -> Snapshot:
        current = _parse(text)
        before = self._previous or current
        if (current.keys() != before.keys() or current["running"].keys() != before["running"].keys()
                or current.get("start") != before.get("start")
                or any(value < before[key][labels] for key, samples in current.items()
                       if key in ("prompt", "generation") or key.endswith(("_count", "_sum"))
                       for labels, value in samples.items())):
            self._previous = current
            raise ValueError("vLLM counters or engine membership changed")
        sample = Snapshot(
            running=sum(map(int, current["running"].values())),
            waiting=sum(map(int, current["waiting"].values())) + sum(map(int, current.get("swapped", {}).values())),
            kv_fraction=max(current.get("kv", {}).values(), default=None),
            ttft_ms=_mean_ms(current, before, "ttft"),
            itl_ms=_mean_ms(current, before, "itl"),
            prefill=current["prompt"] != before["prompt"],
            decoding=current["generation"] != before["generation"],
        )
        self._previous = current
        return sample
