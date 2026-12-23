"""Client group timing for the two-request LIVE19 parallel profile."""

_MARKS = ("start", "body", "content_first", "content_last", "eof", "finish")


def group_time(marks):
    """Split elapsed time using parallel.marks_ns on a single shared clock.

    The first body and first useful text may belong to different clients.
    Only the first three durations form a partition. Body skew can overlap
    them. No assumption about which client finishes first is needed.
    """
    if type(marks) is not list or len(marks) != 2:
        raise ValueError("expected two clients")
    for row in marks:
        if type(row) is not dict or row.keys() != set(_MARKS):
            raise ValueError("expected six client marks")
        previous = 0
        for key in _MARKS:
            value = row[key]
            if type(value) is not int or value < previous:
                raise ValueError("expected ordered nonnegative integer timestamps")
            previous = value

    start = min(row["start"] for row in marks)
    body = min(row["body"] for row in marks)
    first = min(row["content_first"] for row in marks)
    end = max(row["finish"] for row in marks)
    return dict(start_to_body_ns=body - start, body_to_first_ns=first - body,
                first_to_end_ns=end - first, elapsed_ns=end - start,
                body_skew_ns=max(row["body"] for row in marks) - body)
