def _is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def _read(times):
    if not isinstance(times, list) or len(times) < 2:
        raise ValueError("each stream must be a list of at least two times")

    previous = None
    for value in times:
        if not _is_int(value) or value < 0:
            raise ValueError("arrival times must be nonnegative integers")
        if previous is not None and value < previous:
            raise ValueError("arrival times must be nondecreasing")
        previous = value
    return times


def _pause_total(times, phase_start, phase_end, threshold_ns):
    total = 0
    for index in range(1, len(times)):
        previous = times[index - 1]
        current = times[index]
        if current > previous + threshold_ns:
            start = previous + threshold_ns
            end = current
            if start < phase_start:
                start = phase_start
            if end > phase_end:
                end = phase_end
            if start < end:
                total += end - start
    return total


def _next_pause(times, index, phase_start, phase_end, threshold_ns):
    while index + 1 < len(times):
        previous = times[index]
        current = times[index + 1]
        index += 1
        if current <= previous + threshold_ns:
            continue

        start = previous + threshold_ns
        end = current
        if start < phase_start:
            start = phase_start
        if end > phase_end:
            end = phase_end
        if start < end:
            return start, end, index

    return None, None, index


def joint(a, b, threshold_ns):
    if not _is_int(threshold_ns) or threshold_ns < 0:
        raise ValueError("threshold_ns must be a nonnegative integer")
    _read(a)
    _read(b)

    phase_start = a[0] if a[0] > b[0] else b[0]
    phase_end = a[-1] if a[-1] < b[-1] else b[-1]
    if phase_start >= phase_end:
        return None

    a_ns = _pause_total(a, phase_start, phase_end, threshold_ns)
    b_ns = _pause_total(b, phase_start, phase_end, threshold_ns)

    index_a = 0
    index_b = 0
    a_start, a_end, index_a = _next_pause(
        a, index_a, phase_start, phase_end, threshold_ns
    )
    b_start, b_end, index_b = _next_pause(
        b, index_b, phase_start, phase_end, threshold_ns
    )

    both_ns = 0
    while a_start is not None and b_start is not None:
        overlap_start = a_start if a_start > b_start else b_start
        overlap_end = a_end if a_end < b_end else b_end
        if overlap_start < overlap_end:
            both_ns += overlap_end - overlap_start

        if a_end < b_end:
            a_start, a_end, index_a = _next_pause(
                a, index_a, phase_start, phase_end, threshold_ns
            )
        elif b_end < a_end:
            b_start, b_end, index_b = _next_pause(
                b, index_b, phase_start, phase_end, threshold_ns
            )
        else:
            a_start, a_end, index_a = _next_pause(
                a, index_a, phase_start, phase_end, threshold_ns
            )
            b_start, b_end, index_b = _next_pause(
                b, index_b, phase_start, phase_end, threshold_ns
            )

    return {
        "overlap_ns": phase_end - phase_start,
        "a_ns": a_ns,
        "b_ns": b_ns,
        "both_ns": both_ns,
        "either_ns": a_ns + b_ns - both_ns,
    }
