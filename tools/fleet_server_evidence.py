"""Offline TP4 server records. Trust pins come from outside the client capture."""
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
import re

if __package__:
    from .bench_vllm_residual import request_binding
else:
    from bench_vllm_residual import request_binding


@dataclass(frozen=True)
class ServerEvidence:
    """The verifier supplies these independently, never from result.json."""
    path: Path
    sha256: str
    source_id: str
    request_ids: tuple[str, ...] | list[str]

    def __post_init__(self):
        if type(self.request_ids) is list:
            object.__setattr__(self, "request_ids", tuple(self.request_ids))


def _check(condition):
    if not condition:
        raise ValueError("invalid server evidence")


def _unique(items):
    obj = dict(items)
    _check(len(obj) == len(items))
    return obj


def _fields(obj, names):
    _check(type(obj) is dict and obj.keys() == set(names.split()))


def _uint(n):
    _check(type(n) is int and 0 <= n < 2**63)
    return n


def _identifier(value):
    _check(type(value) is str and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._:-]{0,127}", value))
    return value


def calls_sha256(calls):
    """Fingerprint the unchanged client call list for the external collector."""
    return sha256(json.dumps(calls, sort_keys=True, ensure_ascii=True, allow_nan=False,
                             separators=(",", ":")).encode("ascii")).hexdigest()


def _load(pin):
    _check(type(pin) is ServerEvidence and type(pin.sha256) is str
           and re.fullmatch("[a-f0-9]{64}", pin.sha256))
    path = Path(pin.path)
    _check(not path.is_symlink() and path.is_file())
    limit = 2 * 1024**2
    with path.open("rb") as stream:
        raw = stream.read(limit + 1)
    _check(0 < len(raw) <= limit and sha256(raw).hexdigest() == pin.sha256)
    doc = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)
    _fields(doc, "schema source_id calls_sha256 clock first_ns last_ns proxy engine coverage")
    _check(doc["schema"] == "neuro.fleet.server.v1"
           and doc["source_id"] == _identifier(pin.source_id)
           and doc["clock"] == "host_monotonic_ns")
    return doc


def _errors(coverage, first, last):
    """Every source must attest a lossless, reset-free interval, including CUDA OOM."""
    _fields(coverage, "gateway engine rank0 rank1 rank2 rank3")
    result = dict(errors=0, oom=0, preemptions=0)
    for name, row in coverage.items():
        rank = name.startswith("rank")
        _fields(row, "first_ns last_ns complete dropped resets errors oom preemptions"
                + (" cuda_oom" if rank else ""))
        _check(_uint(row["first_ns"]) == first and _uint(row["last_ns"]) == last
               and row["complete"] is True and _uint(row["dropped"]) == _uint(row["resets"]) == 0)
        # Only zero vs nonzero matters. Sources can report the same failure.
        for key in result:
            result[key] += _uint(row[key])
        if rank:
            result["oom"] += _uint(row["cuda_oom"])
    return result


def _index(rows, fields):
    _check(type(rows) is list and len(rows) == 10)
    result = {}
    seen = set()
    for row in rows:
        _fields(row, fields)
        key = _identifier(row["request_id"])
        engine = _identifier(row["engine_id"])
        _check(key not in result and engine not in seen)
        result[key] = row
        seen.add(engine)
    return result


def _intervals(client, proxy, engine):
    _check(proxy["engine_id"] == engine["engine_id"]
           and engine["finish_reason"] == client["finish_reason"]
           and engine["granularity"] == "final_token")
    count = _uint(client["completion_tokens"])
    commits = engine["commits"]
    _check(2 <= count <= 2048 and type(commits) is list and len(commits) == count)
    start = _uint(client["start_ns"])
    sent = _uint(client["post_begin_ns"])
    _check(sent <= _uint(client["post_return_ns"]) <= _uint(client["first_ns"]))
    accepted = _uint(engine["accepted_ns"])
    _check(start <= sent <= _uint(proxy["received_ns"]) <= accepted)
    times = []
    for index, event in enumerate(commits):
        _fields(event, "index time_ns")
        stamp = _uint(event["time_ns"])
        # One distinct final commit per token. Never split a step or fill a gap.
        _check(_uint(event["index"]) == index and (not times or stamp > times[-1]))
        times.append(stamp)
    _check(accepted <= times[0] <= _uint(client["first_ns"])
           and times[-1] <= _uint(engine["finished_ns"]) <= _uint(client["done_ns"]))
    intervals = [(b - a) / 1e6 for a, b in zip(times, times[1:])]
    if "server_itl_ms" in client:
        inline = client["server_itl_ms"]
        _check(inline == intervals and all(type(x) in (float, int) for x in inline))
    return intervals, times[-1]


def read_server_evidence(data, pin):
    """Return intervals and last commit by request ID plus error totals, or raise ValueError.

    Called after the fleet call shape and timeline checks. The pin authenticates
    bytes only if its own provenance has been independently established.
    """
    try:
        doc = _load(pin)
        calls = data["calls"]
        _check(request_binding(calls) == "client_echo"
               and doc["calls_sha256"] == calls_sha256(calls))
        clients = [r for call in calls for r in call["batch"]]
        ids = [r["request_id"] for r in clients]
        _check(type(pin.request_ids) is tuple and len(ids) == 10 and pin.request_ids == tuple(ids))
        first = _uint(doc["first_ns"])
        last = _uint(doc["last_ns"])
        _check(first < last and first == _uint(clients[0]["request_in_ns"])
               and last == _uint(clients[-1]["done_ns"]))
        errors = _errors(doc["coverage"], first, last)
        if "inference_errors" in data:
            inline = data["inference_errors"]
            _fields(inline, "errors oom preemptions")
            _check(all(_uint(inline[k]) == v for k, v in errors.items()))
        proxy = _index(doc["proxy"], "request_id engine_id received_ns")
        engine = _index(doc["engine"], "request_id engine_id accepted_ns finished_ns "
                        "finish_reason granularity commits")
        _check(proxy.keys() == engine.keys() == set(ids))
        return {key: _intervals(row, proxy[key], engine[key])
                for key, row in zip(ids, clients)}, errors
    except (OSError, KeyError, TypeError, IndexError, AttributeError, ValueError,
            RecursionError, OverflowError) as exc:
        raise ValueError("invalid server evidence") from exc
