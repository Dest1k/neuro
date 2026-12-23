"""Offline POST89 sequence counterexample and SPANS88 arithmetic. No grant."""

from fresh_cost import fresh_breakdown


FRESH26_NS = 180_000_000
READ_NS = 200_000_000
HOLD_NS = 350_000_000


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def check_limits(fresh26_ns, read_ns, hold_age_ns):
    for value, limit in ((fresh26_ns, FRESH26_NS), (read_ns, READ_NS),
                         (hold_age_ns, HOLD_NS)):
        require(type(value) is int and 0 <= value < limit, "existing deadline exceeded")


def legacy_sequence(early, parallel, final, hold, grant):
    early()
    parallel()
    final()
    hold()
    grant()


def simplified_sequence(parallel, final, hold, grant):
    """No early evidence is reused; final and HOLD still precede the model grant."""
    parallel()
    final()
    hold()
    grant()


def spans88_facts(document):
    """Recompute the published BOOTTIME breakdown without mixing worker clocks."""
    record = document["series"]["B14"]
    computed = fresh_breakdown(record["fresh88_relative_ns"])
    require(computed == record["fresh88"], "published breakdown mismatch")
    parts = computed["parts_ns"]
    early = sum(parts[key] for key in ("protect_before", "settled_before", "marker_before"))
    final = sum(parts[key] for key in ("settled_after", "marker_after", "protect_after"))
    require(computed["overlap_ns"] == computed["engine_ns"]
            and computed["engine_tail_ns"] == 0, "engine is not fully overlapped")
    return dict(early_ns=early, final_ns=final,
                total_ns=computed["total_ns"],
                outside_ns=computed["outside_ns"],
                engine_fully_overlapped=True)
