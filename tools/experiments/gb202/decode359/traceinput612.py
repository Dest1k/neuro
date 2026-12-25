# SPDX-License-Identifier: MIT
"""Fail-closed conversion of CUPTI kernel9 records into kernels359 cards.

The API/driver records and kernel9 fields come from CUPTI. Role, rank, decode,
generation and stream bindings must be recorded independently at launch time,
for example from an engine/NVTX launch marker. Kernel names and time similarity
are deliberately unused. Timestamps must already share the caller's clock.
"""
from copy import deepcopy
from pathlib import Path
import sqlite3
from uuid import UUID

SCHEMA = "cupti-kernel9-launch-binding.v1"
RANKS = ("0", "1", "2", "3")
ROLES = ("decode", "kraken")
KERNEL_KINDS = {
    "CUPTI_ACTIVITY_KIND_KERNEL",
    "CUPTI_ACTIVITY_KIND_CONCURRENT_KERNEL",
}
API_KINDS = {"CUPTI_ACTIVITY_KIND_DRIVER", "CUPTI_ACTIVITY_KIND_RUNTIME"}


def _uint(value, label, *, positive=False):
    if type(value) is not int or value < (1 if positive else 0) or value >= 2**63:
        raise ValueError(label)
    return value


def _text(value, label):
    if type(value) is not str or not value.strip():
        raise ValueError(label)
    return value


def _rows(raw, field):
    rows = raw.get(field)
    if type(rows) is not list:
        raise ValueError(field)
    return rows


def _interval(value, label):
    if type(value) not in (list, tuple) or len(value) != 2:
        raise ValueError(label)
    start = _uint(value[0], label)
    end = _uint(value[1], label)
    if start >= end:
        raise ValueError(label)
    return start, end


def _correlation_index(rows, label):
    result = {}
    for row in rows:
        if type(row) is not dict:
            raise ValueError(label)
        cid = _uint(row.get("correlationId"), f"{label} correlationId", positive=True)
        if cid in result:
            raise ValueError(f"duplicate {label} correlation")
        result[cid] = row
    return result


def _expected_map(expected):
    if type(expected) is not dict or set(expected) != set(RANKS):
        raise ValueError("expected TP4 rank map")
    result = {}
    process_devices = {}
    gpus = set()
    for rank in RANKS:
        row = expected[rank]
        if type(row) is not dict:
            raise ValueError("expected rank")
        uuid = _text(row.get("uuid"), "expected GPU")
        try:
            gpu = UUID(uuid.removeprefix("GPU-"))
        except ValueError as exc:
            raise ValueError("expected GPU") from exc
        if not gpu.int or gpu.int in gpus:
            raise ValueError("duplicate expected GPU")
        gpus.add(gpu.int)
        device = _uint(row.get("deviceId"), "expected device")
        decode = _text(row.get("decode_context"), "expected decode context")
        kraken = _text(row.get("kraken_context"), "expected kraken context")
        if decode == kraken:
            raise ValueError("ambiguous expected contexts")
        result[rank] = dict(uuid=uuid, deviceId=device,
                            decode_context=decode, kraken_context=kraken)
        for role in ROLES:
            process = _uint(row.get(f"{role}_processId"), f"expected {role} process")
            key = process, device
            if process_devices.setdefault(key, rank) != rank:
                raise ValueError("duplicate expected process/device")
            result[rank][f"{role}_processId"] = process
            for field in ("process_generation", "context_generation"):
                result[rank][f"{role}_{field}"] = _text(
                    row.get(f"{role}_{field}"), f"expected {role} {field}")
    return result


def _contexts(raw):
    result = {}
    identities = set()
    for row in _rows(raw, "contexts"):
        if type(row) is not dict:
            raise ValueError("context record")
        device = _uint(row.get("deviceId"), "context deviceId")
        context = _uint(row.get("contextId"), "context contextId")
        process = _uint(row.get("processId"), "context processId")
        identity = _text(row.get("identity"), "context identity")
        _text(row.get("process_generation"), "process_generation")
        _text(row.get("context_generation"), "context_generation")
        if row.get("boot_id") != raw["boot_id"]:
            raise ValueError("context boot")
        key = process, device, context
        if key in result or identity in identities:
            raise ValueError("duplicate context")
        result[key] = row
        identities.add(identity)
    return result


def _rank_cards(raw, expected, contexts, clock_id):
    ranks = raw.get("ranks")
    if type(ranks) is not dict or set(ranks) != set(RANKS):
        raise ValueError("TP4 rank coverage")
    cards = {}
    for rank in RANKS:
        row = ranks[rank]
        ref = expected[rank]
        if type(row) is not dict:
            raise ValueError("rank record")
        if row.get("uuid") != ref["uuid"]:
            raise ValueError("rank GPU")
        if row.get("deviceId") != ref["deviceId"]:
            raise ValueError("rank device")
        error = _uint(row.get("error_ns"), "rank error_ns")
        coverage = _interval(row.get("coverage_ns"), "rank coverage_ns")
        if _uint(row.get("lost"), "rank lost"):
            raise ValueError("dropped records")
        if _uint(row.get("coverage_gaps"), "rank coverage_gaps"):
            raise ValueError("coverage gap")
        if _uint(row.get("unclassified"), "rank unclassified"):
            raise ValueError("unclassified kernel")
        card = dict(uuid=row["uuid"], clock_id=clock_id,
                    coverage_ns=coverage, error_ns=error, lost=0, events=[])
        for role in ROLES:
            context_id = _uint(row.get(f"{role}_contextId"), f"rank {role} contextId")
            process = _uint(row.get(f"{role}_processId"), f"rank {role} processId")
            if process != ref[f"{role}_processId"]:
                raise ValueError(f"rank {role} process")
            context = contexts.get((process, ref["deviceId"], context_id))
            if context is None or context["identity"] != ref[f"{role}_context"]:
                raise ValueError(f"rank {role} context")
            for field in ("process_generation", "context_generation"):
                if context[field] != ref[f"{role}_{field}"]:
                    raise ValueError(f"rank {role} {field}")
            card[f"{role}_context"] = context["identity"]
        cards[rank] = card
    return cards


def convert(raw, *, expected, decode_id, clock_id):
    """Return original per-rank cards or reject the complete TP4 conversion.

    expected is an independently recorded rank map with uuid, deviceId and both
    context identities, process IDs and process/context generations. No aggregate
    is read. Graph launches and one-to-many/unknown correlations are unsupported.
    """
    if type(raw) is not dict or raw.get("schema") != SCHEMA:
        raise ValueError("schema")
    _text(raw.get("generation"), "capture generation")
    _text(raw.get("boot_id"), "capture boot")
    _text(decode_id, "decode association")
    if raw.get("decode_id") != decode_id:
        raise ValueError("decode association")
    if raw.get("clock_id") != clock_id:
        raise ValueError("clock")
    _text(clock_id, "clock")
    expected = _expected_map(expected)
    device_ranks = {(row[f"{role}_processId"], row["deviceId"]): rank
                    for rank, row in expected.items() for role in ROLES}
    contexts = _contexts(raw)
    cards = _rank_cards(raw, expected, contexts, clock_id)
    apis = _correlation_index(_rows(raw, "api"), "API")
    bindings = _correlation_index(_rows(raw, "bindings"), "binding")
    kernels = _correlation_index(_rows(raw, "kernels"), "kernel")
    if not set(apis) == set(bindings) == set(kernels):
        raise ValueError("launch correlation coverage")

    for cid in sorted(kernels):
        kernel, api, binding = kernels[cid], apis[cid], bindings[cid]
        if kernel.get("kind") not in KERNEL_KINDS:
            raise ValueError("kernel9 record")
        start, end = _interval((kernel.get("start"), kernel.get("end")), "device timestamp")
        if (_uint(kernel.get("graphId"), "graphId")
                or _uint(kernel.get("graphNodeId"), "graphNodeId")):
            raise ValueError("graph launch")
        device = _uint(kernel.get("deviceId"), "kernel deviceId")
        context_id = _uint(kernel.get("contextId"), "kernel contextId")
        stream = _uint(kernel.get("streamId"), "kernel streamId")
        kernel_process = _uint(kernel.get("processId"), "kernel process")
        rank = binding.get("rank")
        role = binding.get("role")
        if rank not in RANKS or role not in ROLES:
            raise ValueError("launch role or rank")
        if binding.get("role_source") != "engine-nvtx":
            raise ValueError("launch role source")
        if binding.get("generation") != raw["generation"]:
            raise ValueError("launch generation")
        if binding.get("decode_id") != decode_id:
            raise ValueError("decode association")
        process_device = kernel_process, device
        if process_device not in device_ranks:
            raise ValueError("kernel process/device")
        if rank != device_ranks[process_device]:
            raise ValueError("launch rank/device")
        if (_uint(binding.get("deviceId"), "launch deviceId") != device
                or expected[rank]["deviceId"] != device):
            raise ValueError("launch device")
        if _uint(binding.get("contextId"), "launch contextId") != context_id:
            raise ValueError("launch context")
        if _uint(binding.get("streamId"), "launch streamId") != stream:
            raise ValueError("launch stream")
        if raw["ranks"][rank][f"{role}_contextId"] != context_id:
            raise ValueError("launch role context")
        context = contexts.get((kernel_process, device, context_id))
        if context is None or context["identity"] != expected[rank][f"{role}_context"]:
            raise ValueError("launch context identity")
        if api.get("kind") not in API_KINDS:
            raise ValueError("launch API kind")
        if _uint(api.get("returnValue"), "launch returnValue"):
            raise ValueError("launch returnValue")
        process = _uint(api.get("processId"), "launch process")
        thread = _uint(api.get("threadId"), "launch thread")
        if (_uint(binding.get("processId"), "launch binding process") != process
                or _uint(binding.get("threadId"), "launch binding thread") != thread
                or kernel_process != process or context["processId"] != process):
            raise ValueError("launch process")
        coverage = cards[rank]["coverage_ns"]
        if not coverage[0] <= start < end <= coverage[1]:
            raise ValueError("kernel outside coverage")
        cards[rank]["events"].append((role, context["identity"], start, end))
    return cards


def _select(database, sql, parameters=()):
    cursor = database.execute(sql, parameters)
    names = [column[0] for column in cursor.description]
    return [dict(zip(names, row)) for row in cursor.fetchall()]


def _sqlite_pid(value, label):
    value = _uint(value, label)
    if value & 0xFFFFFF:
        raise ValueError(label)
    return (value // 0x1000000) % 0x1000000


def _sqlite_pid_tid(value, label):
    value = _uint(value, label)
    return (value // 0x1000000) % 0x1000000, value % 0x1000000


def _sqlite_devices(database):
    gpus = {}
    for row in _select(database, "SELECT id, uuid FROM TARGET_INFO_GPU"):
        gpu_id = _uint(row.get("id"), "target GPU id")
        if gpu_id in gpus:
            raise ValueError("duplicate target GPU")
        gpus[gpu_id] = _text(row.get("uuid"), "target GPU UUID")
    result = {}
    for row in _select(
            database, "SELECT gpuId, cudaId, pid, uuid FROM TARGET_INFO_CUDA_DEVICE"):
        gpu_id = _uint(row.get("gpuId"), "target gpuId")
        cuda_id = _uint(row.get("cudaId"), "target cudaId")
        pid = _uint(row.get("pid"), "target pid")
        uuid = gpus.get(gpu_id)
        if uuid is None or row.get("uuid") not in (None, uuid):
            raise ValueError("GPU UUID mapping")
        key = pid, cuda_id
        if key in result:
            raise ValueError("duplicate CUDA device mapping")
        result[key] = uuid
    return result


def _sqlite_raw(database, manifest):
    if type(manifest) is not dict or manifest.get("schema") != SCHEMA:
        raise ValueError("schema")
    if manifest.get("api") not in (None, []) or manifest.get("kernels") not in (None, []):
        raise ValueError("SQLite input must not contain cached activity rows")
    raw = deepcopy(manifest)
    raw["api"], raw["kernels"] = [], []
    targets = _sqlite_devices(database)
    contexts = _contexts(raw)
    ranks = raw.get("ranks")
    if type(ranks) is not dict:
        raise ValueError("TP4 rank coverage")
    for row in ranks.values():
        if type(row) is not dict:
            raise ValueError("rank record")
        device = _uint(row.get("deviceId"), "rank deviceId")
        uuid = _text(row.get("uuid"), "rank GPU")
        for role in ROLES:
            context_id = _uint(row.get(f"{role}_contextId"), f"rank {role} contextId")
            process = _uint(row.get(f"{role}_processId"), f"rank {role} processId")
            context = contexts.get((process, device, context_id))
            if context is None:
                raise ValueError(f"rank {role} context")
            if targets.get((process, device)) != uuid:
                raise ValueError("CUDA device mapping")

    bindings = _correlation_index(_rows(raw, "bindings"), "binding")
    wanted = sorted(bindings)
    if wanted:
        placeholders = ",".join("?" for _ in wanted)
        kernel_rows = _select(database, """
            SELECT start, end, deviceId, contextId, streamId, correlationId,
                   globalPid, graphId, graphNodeId
            FROM CUPTI_ACTIVITY_KIND_KERNEL
            WHERE correlationId IN (""" + placeholders + ") ORDER BY correlationId", wanted)
        api_rows = _select(database, """
            SELECT globalTid, correlationId, returnValue
            FROM CUPTI_ACTIVITY_KIND_RUNTIME
            WHERE correlationId IN (""" + placeholders + ") ORDER BY correlationId", wanted)
    else:
        kernel_rows, api_rows = [], []
    for row in kernel_rows:
        raw["kernels"].append({
            "kind": "CUPTI_ACTIVITY_KIND_KERNEL",
            "start": row["start"],
            "end": row["end"],
            "deviceId": row["deviceId"],
            "contextId": row["contextId"],
            "streamId": row["streamId"],
            "correlationId": row["correlationId"],
            "processId": _sqlite_pid(row["globalPid"], "kernel globalPid"),
            "graphId": row["graphId"],
            "graphNodeId": row["graphNodeId"],
        })
    for row in api_rows:
        process, thread = _sqlite_pid_tid(row["globalTid"], "runtime globalTid")
        raw["api"].append({
            "kind": "CUPTI_ACTIVITY_KIND_RUNTIME",
            "correlationId": row["correlationId"],
            "processId": process,
            "threadId": thread,
            "returnValue": row["returnValue"],
        })
    return raw


def read_sqlite(database, manifest):
    """Read a bound extract from an Nsight Systems SQLite export.

    manifest supplies independent launch/NVTX bindings and continuous-capture
    evidence. The adapter also checks process-specific CUDA device IDs against
    target GPU UUIDs. Missing tables or mappings reject the conversion.
    """
    try:
        if isinstance(database, sqlite3.Connection):
            return _sqlite_raw(database, manifest)
        if not isinstance(database, (str, Path)):
            raise ValueError("SQLite source")
        path = Path(database).resolve()
        connection = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
        try:
            return _sqlite_raw(connection, manifest)
        finally:
            connection.close()
    except sqlite3.Error as exc:
        raise ValueError(f"SQLite export schema: {exc}") from exc


def convert_sqlite(database, manifest, *, expected, decode_id, clock_id):
    """Convert original Nsight/CUPTI records, then use the same rank contract."""
    raw = read_sqlite(database, manifest)
    return convert(raw, expected=expected, decode_id=decode_id, clock_id=clock_id)
