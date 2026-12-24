def _is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def split(stamps, threshold, neighbor_body, neighbor_first):
    if not _is_int(threshold) or threshold < 0:
        raise ValueError("threshold must be a nonnegative integer")
    if not _is_int(neighbor_body) or neighbor_body < 0:
        raise ValueError("neighbor_body must be a nonnegative integer")
    if not _is_int(neighbor_first) or neighbor_first < 0:
        raise ValueError("neighbor_first must be a nonnegative integer")
    if neighbor_body > neighbor_first:
        raise ValueError("neighbor_body must not exceed neighbor_first")
    if not isinstance(stamps, list) or len(stamps) < 2:
        raise ValueError("stamps must be a list of at least two times")

    before_ns = 0
    middle_ns = 0
    after_ns = 0
    previous = None

    for current in stamps:
        if not _is_int(current) or current < 0:
            raise ValueError("stamps must contain nonnegative integers")
        if previous is not None and current < previous:
            raise ValueError("stamps must be nondecreasing")

        if previous is not None:
            start = previous + threshold
            end = current
            if end > start:
                before_end = end if end < neighbor_body else neighbor_body
                if before_end > start:
                    before_ns += before_end - start

                middle_start = start if start > neighbor_body else neighbor_body
                middle_end = end if end < neighbor_first else neighbor_first
                if middle_end > middle_start:
                    middle_ns += middle_end - middle_start

                after_start = start if start > neighbor_first else neighbor_first
                if end > after_start:
                    after_ns += end - after_start

        previous = current

    return before_ns, middle_ns, after_ns
