# SPDX-License-Identifier: MIT
"""Compare post-sleep and start-to-start full-snapshot scheduling."""


def run_interval(model, *, mode, interval_ns=5_000_000, horizon_ns=20_000_000):
    if mode not in ("post-sleep", "start-to-start"):
        raise ValueError("unknown interval mode")
    if type(interval_ns) is not int or interval_ns <= 0:
        raise ValueError("interval must be positive")
    if type(horizon_ns) is not int or horizon_ns <= 0:
        raise ValueError("horizon must be positive")
    starts = []

    def result(status):
        return dict(status=status, now=model.now, starts=list(starts),
                    inspections=model.inspections, rank_reads=4 * model.inspections,
                    busy_ns=model.busy_ns, sleep_ns=model.sleep_ns)

    while model.now < horizon_ns:
        if model.stop():
            return result("stop")
        if model.revoked():
            return result("revoked")
        if not model.ready():
            return result("not-ready")
        if not model.current():
            return result("current-lost")
        if model.now >= horizon_ns:
            break
        started = model.now
        is_ready = model.inspect()
        starts.append(started)
        if is_ready:
            return result("ready")
        if mode == "post-sleep":
            model.sleep(interval_ns / 1e9)
        else:
            remaining_ns = started + interval_ns - model.now
            if remaining_ns > 0:
                model.sleep(remaining_ns / 1e9)
    return result("stalled")
