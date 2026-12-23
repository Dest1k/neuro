"""Cross-card timing for one replayed HOLD. All durations in nanoseconds."""


def _span(column):
    return max(column) - min(column)


def fleet_skew(rows):
    """Reduce verified group_handoff_ns records in the same request order.

    Each column starts at its request_in_ns on the common worker clock.
    Resume durations start at the shared request_end_ns. A read includes
    observation delay, so report its spread separately from ACK skew.
    """
    if (type(rows) is not dict or len(rows) not in (1, 2, 4)
            or set(rows) != {str(i) for i in range(len(rows))}):
        raise ValueError("expected contiguous card identifiers")
    acks, reads, resumed = [], [], []
    common_grant = None
    for row in rows.values():
        if type(row) is not dict or type(row.get("first")) is not dict:
            raise ValueError("missing handoff")
        ack, read = row.get("to_ack_ns"), row.get("to_read_ns")
        if (type(ack) not in (list, tuple) or type(read) not in (list, tuple)
                or not 1 <= len(ack) == len(read) <= 8 or (acks and len(ack) != len(acks[0]))):
            raise ValueError("misaligned requests")
        first = row["first"]
        grant = first.get("settled_to_grant")
        delay = first.get("grant_to_first")
        total = first.get("settled_to_first")
        if any(type(t) is not int or t < 0 for t in (*ack, *read, grant, delay, total)):
            raise ValueError("invalid duration")
        if any(a > r for a, r in zip(ack, read)):
            raise ValueError("read before acknowledgement")
        if grant + delay != total or (common_grant is not None and grant != common_grant):
            raise ValueError("inconsistent resume")
        common_grant = grant
        acks.append(ack)
        reads.append(read)
        resumed.append(total)

    return dict(ack_span=tuple(map(_span, zip(*acks))),
                read_span=tuple(map(_span, zip(*reads))),
                all_read=tuple(map(max, zip(*reads))),
                resume_span=_span(resumed), all_resumed=max(resumed))
