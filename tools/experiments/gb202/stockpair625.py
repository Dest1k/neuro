# SPDX-License-Identifier: MIT
"""Adapt a future one-load export544 C/C variant to CONTROL618."""
import control618
import order535

SCHEMA = "export544.c-c.v1"
ORDER = control618.ORDER
SPACING = ("pause_ns", "prior_settled_to_start_ns", "prior_eof_to_start_ns")


def _uint(value, label):
    if type(value) is not int or not 0 <= value < 2**63:
        raise ValueError(label)
    return value


def _single(exported, field, position):
    rows = exported.get(field)
    if type(rows) is not list or len(rows) != 1:
        raise ValueError(f"expected one C {field}")
    return rows[0], position


def _rows(exported, field, positions):
    rows = exported.get(field)
    if type(rows) is not list or len(rows) != control618.N:
        raise ValueError(f"expected 20 rows in {field}")
    return list(zip(rows, positions))


def _adapt_row(source, position, load_id, *, first=False):
    if type(source) is not dict:
        raise ValueError("record")
    if source.get("arm") != "C":
        raise ValueError("C-only rows required")
    if (type(source.get("position")) is not int or source["position"] != position
            or source.get("physical_order") != ORDER):
        raise ValueError("C/C position or order")
    if "load_id" in source and source["load_id"] != load_id:
        raise ValueError("one C load required")
    cached = _uint(source.get("cached_tokens"), "cached_tokens")
    if source.get("cache_hit") is not (cached > 0):
        raise ValueError("cache_hit disagrees with actual cached tokens")
    row = order535._record(source, ORDER, source.get("phase"))
    for key in ("gap_p95_ns", "gap_max_ns", "full_tps", "after_first_tps"):
        if key in source and source[key] != row[key]:
            raise ValueError("derived field disagrees with client record")
    if "groups" in source and source["groups"] != len(row["gaps"]) + 1:
        raise ValueError("group count disagrees with gaps")
    row["load_id"] = load_id
    row["sequence"] = position
    if first:
        if any(key in source for key in SPACING):
            raise ValueError("first request has no settling interval")
        row["settle_ns"] = None
        return row
    pause, settled, eof = (_uint(source.get(key), "inter-request spacing")
                           for key in SPACING)
    if not pause <= settled < eof or settled < control618.SETTLE_NS:
        raise ValueError("invalid settling boundaries")
    row["settle_ns"] = settled
    return row


def adapt(exported):
    """Return first, warmup, C0 and C1 without relabeling an OBS/C export."""
    if type(exported) is not dict or exported.get("schema") != SCHEMA:
        raise ValueError("expected export544.c-c.v1 schema")
    if exported.get("physical_order") != ORDER:
        raise ValueError("expected fixed C0_then_C1 order")
    load_id = exported.get("load_id")
    if type(load_id) is not str or not load_id.strip():
        raise ValueError("load_id")
    if exported.get("one_load_verified") is not True:
        raise ValueError("one verified C load required")
    if exported.get("measured_per_block") != control618.N:
        raise ValueError("expected 20 measurements per block")
    if (exported.get("analysis_ready") is not True
            or exported.get("warmed") is not True
            or exported.get("mismatch_positions") != []
            or exported.get("uncovered_positions") != []):
        raise ValueError("incomplete or unmatched C/C export")
    if (exported.get("outliers_removed") is not False
            or exported.get("individual_itl") is not False
            or exported.get("causal_attribution") is not False):
        raise ValueError("invalid export analysis flags")
    indexed = [_single(exported, "first", 0), _single(exported, "warmup", 1)]
    indexed += _rows(exported, "control", range(2, 22))
    indexed += _rows(exported, "treatment", range(22, 42))
    rows = [_adapt_row(row, position, load_id, first=position == 0)
            for row, position in indexed]
    return rows[0], rows[1], rows[2:22], rows[22:42]


def compare_export(exported):
    """Run the unchanged CONTROL618 composition after strict row adaptation."""
    result = control618.compare_blocks(*adapt(exported))
    result["stockpair625"] = {
        "source_schema": SCHEMA,
        "rows_adapted": 42,
        "current_l611_twenty_relabelled_as_two_blocks": False,
    }
    return result
