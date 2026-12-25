# SPDX-License-Identifier: MIT
"""Conservative generation/delivery decomposition of the visible 1→7 boundary."""

KINDS = ("engine", "send", "receive")
RANGES = ((0, 1), (1, 7))
SOURCES = {"engine": {"r43", "dspark"}, "send": {"output"}, "receive": {"client"}}
SEMANTICS = {
    "engine": "cumulative-group-ready",
    "send": "cumulative-group-sent",
    "receive": "cumulative-group-received",
}


def _text(value, label):
    if type(value) is not str or not value.strip():
        raise ValueError(label)
    return value


def _uint(value, label):
    if type(value) is not int or not 0 <= value < 2**63:
        raise ValueError(label)
    return value


def _difference(later, earlier):
    center = later[0] - earlier[0]
    error = later[1] + earlier[1]
    return center, center - error, center + error


def _subtract(left, right):
    return left[0] - right[0], left[1] - right[2], left[2] - right[1]


def _result(values):
    center, lower, upper = values
    return {"observed_ns": center, "lower_ns": lower, "upper_ns": upper}


def _marks(record):
    request = _text(record.get("request_id"), "request identity")
    generation = _text(record.get("generation"), "generation")
    clock = _text(record.get("clock_id"), "clock")
    if (_uint(record.get("lost"), "lost") or _uint(record.get("gaps"), "gaps")
            or record.get("coverage_complete") is not True):
        raise ValueError("incomplete boundary coverage")
    rows = record.get("marks")
    if type(rows) is not list or len(rows) != 6:
        raise ValueError("expected six boundary marks")
    result = {}
    event_ids = set()
    for row in rows:
        if type(row) is not dict:
            raise ValueError("mark")
        kind = row.get("kind")
        pair = (_uint(row.get("from_tokens"), "token boundary"),
                _uint(row.get("to_tokens"), "token boundary"))
        if kind not in KINDS or pair not in RANGES:
            raise ValueError("missing or extra boundary mark")
        key = pair, kind
        if key in result:
            raise ValueError("duplicate boundary mark")
        if (row.get("request_id") != request or row.get("generation") != generation
                or row.get("clock_id") != clock):
            raise ValueError("mark identity or clock")
        if row.get("source") not in SOURCES[kind]:
            raise ValueError("mark source")
        if row.get("semantics") != SEMANTICS[kind]:
            raise ValueError("mark semantics")
        event_id = _text(row.get("event_id"), "event identity")
        if event_id in event_ids:
            raise ValueError("reused event identity")
        event_ids.add(event_id)
        stamp = _uint(row.get("ns"), "mark ns")
        error = _uint(row.get("error_ns"), "mark error_ns")
        result[key] = stamp, error
    if set(result) != {(pair, kind) for pair in RANGES for kind in KINDS}:
        raise ValueError("missing boundary mark")
    return result


def decompose(record):
    """Return bounded components only for six exactly attributed grouped marks.

    Engine-ready is a generation-side handoff, not proof of GPU instruction time.
    No individual-token timing or OBS causality is inferred.
    """
    if type(record) is not dict:
        raise ValueError("record")
    marks = _marks(record)
    first = [marks[(RANGES[0], kind)] for kind in KINDS]
    second = [marks[(RANGES[1], kind)] for kind in KINDS]
    for engine, send, receive in (first, second):
        if not engine[0] <= send[0] <= receive[0]:
            raise ValueError("mark order")
    if not first[0][0] <= second[0][0] or not first[2][0] < second[2][0]:
        raise ValueError("boundary order")
    generation = _difference(second[0], first[0])
    emission = _subtract(_difference(second[1], second[0]),
                         _difference(first[1], first[0]))
    transport = _subtract(_difference(second[2], second[1]),
                          _difference(first[2], first[1]))
    visible = _difference(second[2], first[2])
    if generation[0] + emission[0] + transport[0] != visible[0]:
        raise ValueError("inconsistent decomposition")
    return {
        "schema": "groupedge621.boundary.v1",
        "status": "decomposed",
        "boundary_tokens": [1, 7],
        "visible_gap_ns": _result(visible),
        "generation_side_ns": _result(generation),
        "emission_delay_delta_ns": _result(emission),
        "transport_delay_delta_ns": _result(transport),
        "scope": "single-request grouped boundary; no individual-token or GPU causality",
    }
