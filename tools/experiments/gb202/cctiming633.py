# SPDX-License-Identifier: MIT
"""Attach verified admission617 per-position components to export544 rows."""
from copy import deepcopy

ORDER = "OBS_then_C"
CC_ORDER = "C0_then_C1"
OUTER = ("continue_ns", "permission_ns", "send_ns", "admission_ns")
FIELDS = ("interim_to_intent_ns", "intent_to_body_ns")


def _uint(value):
    if type(value) is not int or not 0 <= value < 2**63:
        raise ValueError("invalid admission timing field")
    return value


def _positions(rows, positions, arm):
    if type(rows) is not list or len(rows) != len(positions):
        raise ValueError("admission row count")
    positions = list(positions)
    for row, position in zip(rows, positions):
        if (type(row) is not dict or type(row.get("position")) is not int
                or row["position"] != position or row.get("arm", arm) != arm):
            raise ValueError("admission role or position offset")
    return rows


def _exported_rows(exported, c_c):
    if c_c:
        specs = (("first", [0], "C"), ("warmup", [1], "C"),
                 ("control", range(2, 22), "C"), ("treatment", range(22, 42), "C"))
    else:
        specs = (("first", [0, 0], None), ("warmup", [1, 1], None),
                 ("control", range(2, 22), "C"), ("treatment", range(2, 22), "OBS"))
    result = []
    for field, positions, fixed_arm in specs:
        rows = exported.get(field)
        positions = list(positions)
        if type(rows) is not list or len(rows) != len(positions):
            raise ValueError("export row count")
        for index, (row, position) in enumerate(zip(rows, positions)):
            if type(row) is not dict or row.get("position") != position:
                raise ValueError("export position offset or shuffled rows")
            arm = row.get("arm")
            expected_arm = fixed_arm or ("C", "OBS")[index]
            if arm != expected_arm:
                raise ValueError("export role mismatch")
            result.append((row, arm, position))
    return result


def _attach(exported, admission, *, c_c):
    if c_c:
        if (admission.get("schema") != "admission617.c-c.v1"
                or admission.get("physical_order") != CC_ORDER
                or admission.get("measured_per_block") != 20
                or admission.get("one_load_verified") is not True
                or admission.get("load_id") != exported["load_id"]):
            raise ValueError("C/C admission schema, order or load")
        admission_rows = {"C": _positions(admission.get("rows", {}).get("C"),
                                          range(42), "C")}
    else:
        if (admission.get("schema") != "admission617.v1"
                or admission.get("physical_order") != ORDER
                or admission.get("measured_per_arm") != 20):
            raise ValueError("admission617 schema or order")
        rows = admission.get("rows")
        if type(rows) is not dict or set(rows) != {"C", "OBS"}:
            raise ValueError("admission role coverage")
        admission_rows = {arm: _positions(rows[arm], range(22), arm)
                          for arm in ("C", "OBS")}
    for source, arm, position in _exported_rows(exported, c_c):
        verified = admission_rows[arm][position]
        for key in OUTER:
            if _uint(source.get(key)) != _uint(verified.get(key)):
                raise ValueError("outer admission duration changed")
        first = _uint(verified.get(FIELDS[0]))
        second = _uint(verified.get(FIELDS[1]))
        if first + second != source["permission_ns"]:
            raise ValueError("intent components do not equal permission")
        if (source["continue_ns"] + source["permission_ns"] + source["send_ns"]
                != source["admission_ns"]):
            raise ValueError("outer admission identity")
        source[FIELDS[0]], source[FIELDS[1]] = first, second


def attach(exported, admission):
    """Return an augmented copy; admission617 has already verified source evidence.

    Original mode consumes admission617.v1 rows for C/OBS positions 0..21.
    Future C/C mode consumes admission617.c-c.v1 rows for C positions 0..41.
    Neither raw timestamps nor real request/activation identifiers are returned.
    """
    if type(exported) is not dict or type(admission) is not dict:
        raise ValueError("record")
    c_c = exported.get("schema") == "export544.c-c.v1"
    if not c_c and exported.get("schema") != "export544.v1":
        raise ValueError("export schema")
    expected_order = CC_ORDER if c_c else ORDER
    if exported.get("physical_order") != expected_order:
        raise ValueError("export order")
    if c_c and exported.get("one_load_verified") is not True:
        raise ValueError("one C load required")
    result = deepcopy(exported)
    _attach(result, admission, c_c=c_c)
    result["cctiming633"] = {
        "fields_added": list(FIELDS),
        "rows_attached": 42 if c_c else 44,
        "raw_timestamps_exported": False,
        "hot_path_changed": False,
        "source_evidence": "verified by admission617 before projection",
    }
    return result
