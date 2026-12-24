# SPDX-License-Identifier: MIT
"""Offsets from the first grant write to grant, admission, and completion."""
from tools.experiments.gb202.decode359 import fanout449


def summarize(writes, cards, *, expected, clock_id, revoke_ns):
    """Keep fanout validation and report offsets from the first grant start."""
    fanout = fanout449.summarize(
        writes,
        cards,
        expected=expected,
        clock_id=clock_id,
        revoke_ns=revoke_ns,
    )
    origin = writes[0].begin_ns
    by_rank = {}
    for rank, row in fanout["by_rank"].items():
        grant_offset = writes[int(rank)].begin_ns - origin
        admit = row["grant_to_admit_ns"]
        completion = row["grant_to_completion_ns"]
        by_rank[rank] = {
            "grant_offset_ns": grant_offset,
            "admit_offset_ns": (
                None if admit is None else grant_offset + admit),
            "completion_offset_ns": (
                None if completion is None
                else grant_offset + completion),
        }

    work = fanout["ranks_with_work"]
    all_work = (
        set(work) == set(by_rank)
        and all(by_rank[rank]["admit_offset_ns"] is not None
                and by_rank[rank]["completion_offset_ns"] is not None
                for rank in by_rank)
    )
    if all_work:
        admits = [by_rank[rank]["admit_offset_ns"] for rank in by_rank]
        completions = [
            by_rank[rank]["completion_offset_ns"] for rank in by_rank]
        admit_spread = max(admits) - min(admits)
        last_completion = max(completions)
    else:
        admit_spread = None
        last_completion = None

    return {
        "by_rank": by_rank,
        "admit_spread_ns": admit_spread,
        "last_completion_ns": last_completion,
        "ranks_with_work": work,
    }
