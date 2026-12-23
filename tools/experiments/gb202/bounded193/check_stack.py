def check_stack(hold_ms, worker, env, floor, ceiling, alarm, parent, peer):
    """Validate the timing stack and return adjacent millisecond gaps."""
    values = (hold_ms, worker, env, floor, ceiling, alarm, parent, peer)
    for value in values:
        if type(value) is not int or value <= 0:
            raise ValueError("all arguments must be positive ints")

    if not (floor <= env <= ceiling <= 120):
        raise ValueError("env is outside floor..ceiling or ceiling exceeds 120")
    if not (hold_ms < worker * 1000):
        raise ValueError("hold_ms must be less than worker")
    if not (worker < env < alarm < parent < peer):
        raise ValueError("worker/env/alarm/parent/peer order is invalid")

    worker_ms = worker * 1000
    env_ms = env * 1000
    alarm_ms = alarm * 1000
    parent_ms = parent * 1000
    peer_ms = peer * 1000
    return (
        worker_ms - hold_ms,
        env_ms - worker_ms,
        alarm_ms - env_ms,
        parent_ms - alarm_ms,
        peer_ms - parent_ms,
    )
