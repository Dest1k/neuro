def gap_span(wait_ns, read_ns, gap_ns):
    """Return exact ranges for the previous tail and current pre-mark segment."""
    if (type(wait_ns) is not int or type(read_ns) is not int or
            type(gap_ns) is not int):
        raise ValueError("arguments must be ints")
    if wait_ns <= 0 or gap_ns <= 0 or read_ns < 0:
        raise ValueError("wait_ns and gap_ns must be positive; read_ns non-negative")
    if gap_ns < wait_ns:
        raise ValueError("gap_ns is smaller than wait_ns")

    extra = gap_ns - wait_ns
    previous_tail = (max(0, extra - read_ns), extra)
    current_prefix = (0, min(read_ns, extra))
    return (previous_tail, current_prefix)
