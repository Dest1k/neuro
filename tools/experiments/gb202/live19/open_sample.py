"""Public service observations around inert file transfers only.

The callback reads and validates the whole site snapshot. It must not issue
a grant, execute a worker, write a chunk, or remove anything. The coordinator
reconciles an unresolved request on its one-second tick when the worker is
idle. Only that specific transient state merits a fresh read.
"""


def open_sample(observe, sleep):
    for attempt in range(3):
        value, state = observe()
        # Separate lines identify the cause even in a frames-only incident log.
        assert state["benchmark_hold"] is False
        assert state["model_hold"] is False
        assert state["miner_resume_hold"] is False
        assert state["gpu_unknown"] is False
        assert state["stop_failed"] is False
        count = state["unknown"]
        assert type(count) is int and count >= 0
        if not count:
            return value
        if attempt == 2:
            raise ValueError("unresolved coordinator request")
        sleep(1.05)
