# SPDX-License-Identifier: MIT
"""Bounded, nonblocking iteration snapshots over local Linux UNIX datagrams."""
from dataclasses import dataclass
import json
import math
import select
import socket
import struct
import time
from types import MappingProxyType
import zlib

MAX_PACKET = 2048
MAX_READ = 16
TTL_NS = 350_000_000
_STATS_KEYS = frozenset({
    "running", "waiting", "skipped_waiting", "kv_ppm", "iteration_index",
    "ctx_requests", "ctx_tokens", "generation_requests", "generation_tokens",
    "elapsed_ns", "is_dummy", "iteration_wall_ns", "frontend_lag_ns",
})
_DETAIL_STATS_KEYS = _STATS_KEYS - {"iteration_wall_ns", "frontend_lag_ns"}
_SCHEDULER_KEYS = frozenset({"running", "waiting", "skipped_waiting", "kv_ppm"})
_DETAIL_KINDS = frozenset({"snapshot", "details:no_timestamp"})
_NONTERMINAL_KINDS = _DETAIL_KINDS | {"empty:no_stats", "empty:no_details"}
_TOP_KEYS = frozenset({
    "version", "kind", "generation", "sequence", "engine_index", "source_time_ns",
    "stats",
})
_INT64 = 2**63 - 1


def _uint(value, limit=_INT64):
    if type(value) is not int or not 0 <= value <= limit:
        raise ValueError("invalid integer")
    return value


def _channel_address(channel, suffix=""):
    if (not isinstance(channel, str)
            or not 1 <= len(channel) <= 64
            or any(c not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_.-"
                   for c in channel)):
        raise ValueError("invalid channel")
    address = f"\0neuro-bridge244.{channel}{suffix}"
    if len(address.encode("ascii")) > 107:
        raise ValueError("channel is too long")
    return address


def _writer_address(channel, generation, engine_index):
    _channel_address(channel)
    address = f"\0neuro-w.{channel}.{generation:x}.{engine_index}"
    if len(address.encode("ascii")) > 107:
        raise ValueError("channel is too long")
    return address


def _json_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate field")
        result[key] = value
    return result


def _encode(body):
    payload = json.dumps(body, sort_keys=True, separators=(",", ":"),
                         ensure_ascii=True, allow_nan=False).encode("ascii")
    if len(payload) > MAX_PACKET:
        raise ValueError("snapshot is too large")
    return payload + struct.pack("!I", zlib.crc32(payload))


def _decode(data):
    if type(data) is not bytes or not 4 <= len(data) <= MAX_PACKET + 4:
        raise ValueError("packet")
    payload, checksum = data[:-4], data[-4:]
    if zlib.crc32(payload) != struct.unpack("!I", checksum)[0]:
        raise ValueError("checksum")
    body = json.loads(payload.decode("ascii"), object_pairs_hook=_json_object,
                      parse_constant=lambda _: (_ for _ in ()).throw(ValueError("nonfinite")))
    if (not isinstance(body, dict) or set(body) != _TOP_KEYS
            or type(body["version"]) is not int or body["version"] != 1):
        raise ValueError("schema")
    kind = body["kind"]
    if kind not in _NONTERMINAL_KINDS | {"stop", "unsupported"}:
        raise ValueError("kind")
    generation = _uint(body["generation"])
    sequence = _uint(body["sequence"])
    engine_index = _uint(body["engine_index"], 2**31 - 1)
    source_time_ns = _uint(body["source_time_ns"])
    if not generation or not sequence:
        raise ValueError("identity")
    raw_stats = body["stats"]
    if kind in ("stop", "unsupported", "empty:no_stats"):
        if raw_stats is not None:
            raise ValueError("status payload")
        return kind, Snapshot(generation, sequence, engine_index, source_time_ns,
                              MappingProxyType({}), kind)
    if not isinstance(raw_stats, dict):
        raise ValueError("stats schema")
    if kind == "snapshot":
        expected = _STATS_KEYS
    elif kind == "details:no_timestamp":
        expected = _DETAIL_STATS_KEYS
    else:
        expected = set(_SCHEDULER_KEYS)
        if {"iteration_wall_ns", "frontend_lag_ns"} <= set(raw_stats):
            expected |= {"iteration_wall_ns", "frontend_lag_ns"}
    if set(raw_stats) != expected:
        raise ValueError("stats schema")
    stats = {name: _uint(raw_stats[name]) for name in expected}
    if stats.get("kv_ppm", 0) > 1_000_000 or stats.get("is_dummy", 0) > 1:
        raise ValueError("stats range")
    return kind, Snapshot(generation, sequence, engine_index, source_time_ns,
                          MappingProxyType(stats), kind)


@dataclass(frozen=True)
class Snapshot:
    generation: int
    sequence: int
    engine_index: int
    source_time_ns: int
    stats: object
    kind: str = "snapshot"


@dataclass(frozen=True)
class ReadResult:
    snapshot: Snapshot | None
    error: str | None
    observations: object = ()

    @property
    def valid(self):
        return self.snapshot is not None and self.error is None


def scheduler_values(scheduler_stats):
    if scheduler_stats is None:
        raise ValueError("missing scheduler stats")

    def count(name):
        return _uint(getattr(scheduler_stats, name), 2**31 - 1)

    usage = getattr(scheduler_stats, "kv_cache_usage")
    if type(usage) is bool or not isinstance(usage, (int, float)) or not math.isfinite(usage):
        raise ValueError("invalid scalar")
    if not 0 <= usage <= 1:
        raise ValueError("scalar outside range")
    return {
        "running": count("num_running_reqs"),
        "waiting": count("num_waiting_reqs"),
        "skipped_waiting": count("num_skipped_waiting_reqs"),
        "kv_ppm": round(usage * 1_000_000),
    }


def detail_values(details):
    if details is None:
        raise ValueError("missing iteration details")

    def count(name, limit=_INT64):
        return _uint(getattr(details, name), limit)

    elapsed = getattr(details, "elapsed_ms")
    if (type(elapsed) is bool or not isinstance(elapsed, (int, float))
            or not math.isfinite(elapsed) or elapsed < 0):
        raise ValueError("invalid elapsed")
    is_dummy = getattr(details, "is_dummy")
    if type(is_dummy) is not bool:
        raise ValueError("invalid dummy marker")
    return {
        "iteration_index": count("iteration_index"),
        "ctx_requests": count("num_ctx_requests", 2**31 - 1),
        "ctx_tokens": count("num_ctx_tokens"),
        "generation_requests": count("num_generation_requests", 2**31 - 1),
        "generation_tokens": count("num_generation_tokens"),
        "elapsed_ns": _uint(round(elapsed * 1_000_000)),
        "is_dummy": int(is_dummy),
    }


def iteration_wall_value(iteration_stats):
    if iteration_stats is None:
        return None
    timestamp = getattr(iteration_stats, "iteration_timestamp")
    if (type(timestamp) is bool or not isinstance(timestamp, (int, float))
            or not math.isfinite(timestamp) or timestamp <= 0):
        raise ValueError("invalid iteration timestamp")
    return _uint(round(timestamp * 1_000_000_000))


def iteration_values(scheduler_stats, iteration_stats):
    """Extract pinned numeric fields for a complete, timestamped output."""
    if scheduler_stats is None or iteration_stats is None:
        raise ValueError("missing scheduler stats")
    return {
        **scheduler_values(scheduler_stats),
        **detail_values(getattr(scheduler_stats, "iteration_details", None)),
        "iteration_wall_ns": iteration_wall_value(iteration_stats),
    }


class SnapshotAdapter:
    """One writer per DP engine. The reader must bind before the first record."""
    def __init__(self, channel, generation, *, engine_index=0, ttl_ns=TTL_NS,
                 clock=time.monotonic_ns, wall_clock=time.time_ns):
        self.generation = _uint(generation)
        self.engine_index = _uint(engine_index, 2**31 - 1)
        if not self.generation or type(ttl_ns) is not int or not 0 < ttl_ns <= 60_000_000_000:
            raise ValueError("invalid writer configuration")
        self.ttl_ns = ttl_ns
        self._channel = _channel_address(channel)
        self._clock = clock
        self._wall_clock = wall_clock
        self._sequence = 0
        self._last_iteration = -1
        self._closed = False
        self._socket = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        self._socket.setblocking(False)
        try:
            self._socket.bind(_writer_address(channel, self.generation, self.engine_index))
            self._socket.connect(self._channel)
        except BaseException:
            self._socket.close()
            raise

    def _publish(self, kind, stats):
        self._sequence += 1
        body = dict(version=1, kind=kind, generation=self.generation,
                    sequence=self._sequence, engine_index=self.engine_index,
                    source_time_ns=self._clock(), stats=stats)
        packet = _encode(body)
        if self._socket.send(packet) != len(packet):
            raise OSError("incomplete datagram")

    def record(self, scheduler_stats, iteration_stats, *, engine_idx=0):
        if self._closed:
            return False
        try:
            if engine_idx != self.engine_index:
                raise ValueError("engine mismatch")
            iteration_wall_ns = iteration_wall_value(iteration_stats)
            frontend_lag_ns = None
            if iteration_wall_ns is not None:
                frontend_lag_ns = self._wall_clock() - iteration_wall_ns
                if not 0 <= frontend_lag_ns < self.ttl_ns:
                    raise ValueError("frontend age")

            if scheduler_stats is None:
                self._publish("empty:no_stats", None)
                return True
            details = getattr(scheduler_stats, "iteration_details", None)
            if details is None:
                stats = scheduler_values(scheduler_stats)
                if iteration_wall_ns is not None:
                    stats.update(iteration_wall_ns=iteration_wall_ns,
                                 frontend_lag_ns=frontend_lag_ns)
                self._publish("empty:no_details", stats)
                return True

            stats = {**scheduler_values(scheduler_stats), **detail_values(details)}
            if stats["iteration_index"] <= self._last_iteration:
                raise ValueError("iteration order")
            if iteration_wall_ns is None:
                self._publish("details:no_timestamp", stats)
            else:
                stats.update(iteration_wall_ns=iteration_wall_ns,
                             frontend_lag_ns=frontend_lag_ns)
                self._publish("snapshot", stats)
            self._last_iteration = stats["iteration_index"]
            return True
        except (ValueError, TypeError, AttributeError, OverflowError):
            self.close("unsupported")
            return False
        except OSError:
            self.crash()
            return False

    def crash(self):
        if not self._closed:
            self._closed = True
            self._socket.close()

    def close(self, kind="stop"):
        if self._closed:
            return
        try:
            self._publish(kind, None)
        except (OSError, ValueError):
            pass
        self.crash()


class SnapshotReader:
    """Independent nonblocking reader with terminal failure on integrity loss."""
    def __init__(self, channel, generation, *, engine_index=0,
                 ttl_ns=TTL_NS, clock=time.monotonic_ns, wall_clock=time.time_ns):
        self.generation = _uint(generation)
        self.engine_index = _uint(engine_index, 2**31 - 1)
        if not self.generation or type(ttl_ns) is not int or not 0 < ttl_ns <= 60_000_000_000:
            raise ValueError("invalid reader configuration")
        self.ttl_ns = ttl_ns
        self._clock = clock
        self._wall_clock = wall_clock
        self._expected_sequence = 1
        self._last_iteration = -1
        self._last_snapshot = self._error = None
        self._socket = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        self._socket.setblocking(False)
        try:
            self._socket.bind(_channel_address(channel))
        except BaseException:
            self._socket.close()
            raise

    @property
    def last_snapshot(self):
        return self._last_snapshot

    def _fail(self, reason):
        if self._error is None:
            self._error = reason
            self._socket.close()
        return ReadResult(None, self._error)

    def _receive(self):
        try:
            return self._socket.recv(MAX_PACKET + 5)
        except BlockingIOError:
            return None
        except OSError:
            return self._fail("transport")

    def wait_readable(self, timeout):
        """Wait for a datagram with a finite timeout, without active polling."""
        if self._error is not None:
            return False
        if (type(timeout) is bool or not isinstance(timeout, (int, float))
                or not math.isfinite(timeout) or not 0 <= timeout <= 3600):
            raise ValueError("invalid timeout")
        return bool(select.select([self._socket], [], [], timeout)[0])

    def read(self):
        if self._error is not None:
            return ReadResult(None, self._error)
        packets = []
        for _ in range(MAX_READ):
            data = self._receive()
            if isinstance(data, ReadResult):
                return data
            if data is None:
                break
            packets.append(data)
        else:
            extra = self._receive()
            if isinstance(extra, ReadResult):
                return extra
            if extra is not None:
                return self._fail("backlog")

        observed = []
        now = self._clock()
        wall_now = self._wall_clock()
        for data in packets:
            try:
                kind, snapshot = _decode(data)
                if snapshot.generation != self.generation:
                    raise ValueError("generation")
                if snapshot.engine_index != self.engine_index:
                    raise ValueError("engine")
                if snapshot.sequence != self._expected_sequence:
                    raise ValueError("sequence")
                if snapshot.source_time_ns > now:
                    raise ValueError("future")
                if now - snapshot.source_time_ns >= self.ttl_ns:
                    raise ValueError("stale")
                if "iteration_wall_ns" in snapshot.stats and snapshot.stats["iteration_wall_ns"] > wall_now:
                    raise ValueError("future iteration")
                if ("iteration_wall_ns" in snapshot.stats
                        and wall_now - snapshot.stats["iteration_wall_ns"] >= self.ttl_ns):
                    raise ValueError("stale iteration")
                if kind in _DETAIL_KINDS and snapshot.stats["iteration_index"] <= self._last_iteration:
                    raise ValueError("iteration")
                self._expected_sequence += 1
                if kind not in _NONTERMINAL_KINDS:
                    return self._fail(kind)
                if kind in _DETAIL_KINDS:
                    self._last_iteration = snapshot.stats["iteration_index"]
                self._last_snapshot = snapshot
                observed.append(snapshot)
            except (ValueError, TypeError, KeyError, UnicodeError, json.JSONDecodeError):
                return self._fail("integrity")

        snapshot = self._last_snapshot
        if snapshot is None:
            return ReadResult(None, "no_data")
        if snapshot.source_time_ns > now:
            return self._fail("future")
        if now - snapshot.source_time_ns >= self.ttl_ns:
            return self._fail("stale")
        if "iteration_wall_ns" in snapshot.stats and snapshot.stats["iteration_wall_ns"] > wall_now:
            return self._fail("future")
        if ("iteration_wall_ns" in snapshot.stats
                and wall_now - snapshot.stats["iteration_wall_ns"] >= self.ttl_ns):
            return self._fail("stale")
        return ReadResult(snapshot, None, tuple(observed))

    def close(self):
        if self._error is None:
            self._error = "closed"
            self._socket.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()
