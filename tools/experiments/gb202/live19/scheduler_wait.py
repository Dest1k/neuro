"""Read the eight optional scheduler samples of a completed or cancelled poll."""


def attribute(sample):
    """Report each bracket separately. A signed residual is only an estimate.

    Wait counters bracket the call and CPU timer reads. They include time
    outside the call and may update at different instants. Never interpret
    an unavailable counter as zero or sum waiting across workers.
    """
    intervals = sample["intervals"]
    waits = sample.get("waits", (None,) * 8)
    if len(intervals) != 26 or len(waits) != 8:
        raise ValueError("unexpected poll size")
    result = []
    for i, metrics in enumerate(waits):
        slot = 6 * (i // 2) + 5 * (i % 2)
        start, end = intervals[1 + slot]
        if (type(start) is not int or type(end) is not int or start < -1
                or (end != -1 and not 0 <= start <= end)):
            raise ValueError("bad interval")
        wall = None if end == -1 else end - start
        row = dict(slot=slot, wall_ns=wall, cpu_ns=None, wait_ns=None,
                   bracket_extra_ns=None, residual_ns=None)
        if metrics is not None:
            if (wall is None or len(metrics) != 3 or
                    any(type(t) is not int or t >= 2**63 for t in metrics)):
                raise ValueError("unbound scheduler sample")
            cpu, wait, extra = metrics
            if cpu < 0 or wait < -1 or extra < 0:
                raise ValueError("bad scheduler sample")
            row.update(cpu_ns=cpu, bracket_extra_ns=extra)
            if wait >= 0:
                row.update(wait_ns=wait, residual_ns=wall - cpu - wait)
        result.append(row)
    return result
