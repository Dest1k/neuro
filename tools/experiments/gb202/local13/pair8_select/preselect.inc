def preselect(created):
    """Sample before arming. No socket identity or permission survives this call."""
    start = now()
    samples = []

    def elapsed():
        stamp = now()
        _need(created <= start <= stamp < min(start + 8*NS, created + 13*NS))
        return stamp - start

    try:
        for index in range(32):
            require_active()
            elapsed()
            raw = raw_front()
            require_active()
            pending = set()
            peers = _snapshot(raw, address, PROXY, None, pending)
            if not pending:
                _need(front(raw, address, PROXY) == peers)
            require_active()
            age = elapsed()
            samples.append([age, len(peers), len(pending)])
            if not pending:
                return samples
            _need(index < 31 and age + 100_000_000 < 8*NS
                  and start + age + 100_000_000 < created + 13*NS)
            time.sleep(.1)
    except Exception as exc:
        exc.selection_history = samples
        raise
    raise AssertionError("no selection")
