"""Pure checks for the load observations of a held GB202 probe.

Apply to the values already read. A later summary with boolean queue flags
cannot serve as a raw observation. These checks cover load only.
"""


def held_load_ok(status, clients, held):
    """Match one raw status and the separate connection count to the held pair."""
    if type(status) is not dict or type(held) is not tuple or len(held) != 2:
        return False
    if type(clients) is not int or clients != 0:
        return False
    miner = status.get("miner_generation")
    runtime = status.get("runtime_generation")
    if (type(miner) is not int or type(runtime) is not int
            or type(held[0]) is not int or type(held[1]) is not int
            or (miner, runtime) != held):
        return False
    for name in ("queued", "active", "unknown"):
        entries = status.get(name)
        if type(entries) is not list or entries:
            return False
    return (status.get("power_commissioned") is True
            and status.get("gpu_unknown") is False
            and status.get("miner_resume_hold") is False
            and status.get("stop_failed") is False
            and status.get("engine_state") == "ready"
            and status.get("mining_enabled") is True
            and status.get("model_hold") is False
            and status.get("benchmark_hold") is True
            and status.get("miner_running") is False
            and status.get("srb_state") == "stopped")


def idle_counters_ok(unknown, demand):
    """Check the local unknown-connection counter and a single demand reading."""
    return type(unknown) is int and unknown == 0 and type(demand) is int and demand == 0
