# SPDX-License-Identifier: MIT
"""One-pulse yield timing across a strictly bound rank set."""
from uuid import UUID

from tools.experiments.gb202.decode359 import timing359


def _gpu_uuid(value):
    if type(value) is not str:
        raise ValueError("invalid GPU UUID")
    text = value.removeprefix("GPU-")
    gpu = UUID(text)
    if not gpu.int or text.lower() not in (gpu.hex, str(gpu)):
        raise ValueError("invalid GPU UUID")
    return gpu


def summarize(cards, *, expected, clock_id, revoke_ns):
    """Report one shared revocation on the selected ranks of a single pulse.

    Pass two explicit rank maps and the earliest common revocation timestamp.
    ranks_with_work names confirmed compute returns, independent of tile count.
    The two maxima may come from different ranks. Neither measures kernel time.
    """
    if type(cards) is not dict or type(expected) is not dict or len(cards) not in (1, 2, 4):
        raise ValueError("expected rank maps for 1, 2 or 4 GPUs")
    ranks = tuple(map(str, range(len(cards))))
    if set(cards) != set(ranks) or set(expected) != set(ranks):
        raise ValueError("rank mismatch")
    if type(clock_id) is not str or not clock_id.strip():
        raise ValueError("invalid clock")
    if type(revoke_ns) is not int or revoke_ns <= 0:
        raise ValueError("invalid revoke")

    devices, generations = set(), set()
    for rank in ranks:
        card, ref = cards[rank], expected[rank]
        if type(card) is not dict or type(ref) is not dict:
            raise ValueError("invalid card or binding")
        if card.get("clock_id") != clock_id or type(card.get("output")) is not bytes:
            raise ValueError("clock mismatch or missing log")
        gpu = _gpu_uuid(card.get("uuid"))
        generation = card.get("generation")
        if gpu != _gpu_uuid(ref.get("uuid")) or gpu in devices:
            raise ValueError("unbound or repeated GPU")
        if (type(generation) is not str or generation != ref.get("generation")
                or generation == "0" * 32 or generation in generations):
            raise ValueError("unbound or repeated worker generation")
        devices.add(gpu)
        generations.add(generation)

    # timing359 checks each generation against its original log.
    try:
        by_rank = {rank: timing359.timing(cards[rank], revoke_ns=revoke_ns)
                   for rank in ranks}
    except (KeyError, TypeError, IndexError) as exc:
        raise ValueError("incomplete worker evidence") from exc

    return {
        "by_rank": by_rank,
        "max_outstanding_ns": max(
            row["outstanding_ns"] for row in by_rank.values()),
        "max_revoke_to_ack_ns": max(
            row["revoke_to_ack_ns"] for row in by_rank.values()),
        "ranks_with_work": [
            rank for rank in ranks
            if by_rank[rank]["grant_to_completion_ns"] is not None
        ],
    }
