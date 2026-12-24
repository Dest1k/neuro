# SPDX-License-Identifier: MIT
"""Bind publish writes to one-pulse yield timing and HOLD fanout delays."""
from tools.experiments.gb202.decode359 import publish359, yield446


_WIDTHS = (1, 2, 4)


def _ns(value):
    return type(value) is int and 0 <= value < 2**63


def _checked_writes(writes):
    if type(writes) not in (tuple, list) or len(writes) != 8:
        raise ValueError("incomplete fanout writes")
    previous_end = 0
    for write in writes:
        if type(write) is not publish359.Write:
            raise ValueError("invalid write")
        if (type(write.rank) is not int or not 0 <= write.rank < 4
                or type(write.duty) is not int or write.duty not in (0, 1)
                or type(write.release) is not bool
                or not _ns(write.begin_ns) or write.begin_ns <= 0
                or not _ns(write.end_ns) or write.end_ns <= 0
                or write.begin_ns > write.end_ns
                or not _ns(write.sequence) or write.sequence <= 0
                or write.begin_ns < previous_end):
            raise ValueError("invalid write")
        previous_end = write.end_ns

    for rank in range(4):
        grant, hold = writes[rank], writes[4 + rank]
        if (grant.rank != rank or grant.release is not False
                or hold.rank != rank or hold.release is not True
                or hold.duty != 0 or hold.sequence != grant.sequence + 1):
            raise ValueError("broken fanout order or sequence")
    duties = tuple(write.duty for write in writes[:4])
    width = next(
        (n for n in _WIDTHS
         if duties == (1,) * n + (0,) * (4 - n)),
        None,
    )
    if width is None:
        raise ValueError("invalid active ranks")
    return width


def summarize(writes, cards, *, expected, clock_id, revoke_ns):
    """Decompose the selected ranks' time to the ACK stamp after a shared revoke.

    Supply the complete Publisher.writes tuple and independently bound logs.
    A worker can observe a command before send returns. Intervals therefore
    start at the beginning of each HOLD write. Other ranks supply ordering
    evidence only. A partial publication has no result from this function.
    """
    width = _checked_writes(writes)
    active = tuple(str(rank) for rank in range(width))
    if type(cards) is not dict or type(expected) is not dict:
        raise ValueError("expected rank maps")
    if any(rank not in cards or rank not in expected for rank in active):
        raise ValueError("incomplete selected ranks")
    selected = {rank: cards[rank] for rank in active}
    reference = {rank: expected[rank] for rank in active}
    result = yield446.summarize(
        selected,
        expected=reference,
        clock_id=clock_id,
        revoke_ns=revoke_ns,
    )

    by_rank = {}
    for rank in active:
        index = int(rank)
        grant, hold = writes[index], writes[4 + index]
        # yield446 already checked the frame types and chronology.
        commands = selected[rank]["commands"]
        for write in (grant, hold):
            frame = commands.get(write.sequence)
            if frame is None or tuple(frame) != (write.begin_ns, write.end_ns, write.duty):
                raise ValueError("unmatched publisher write")
        row = result["by_rank"][rank]
        revoke_to_send = hold.begin_ns - revoke_ns
        by_rank[rank] = dict(
            row,
            revoke_to_send_ns=revoke_to_send,
            send_to_seen_ns=row["revoke_to_seen_ns"] - revoke_to_send,
            seen_to_ack_ns=(
                row["revoke_to_ack_ns"] - row["revoke_to_seen_ns"]),
        )

    result = dict(result)
    result["by_rank"] = by_rank
    return result
