def raw_front():
    return text("ss","-atnpeiOH","sport","=",":30000")


def eligible_front(watcher,count,go):
    """Observe only the original pending sockets, before the first restriction."""
    prior = unproven = None
    samples = []
    try:
        for index in range(8):
            require_active()
            _need(watcher.count()==count and not watcher.watch(0))
            _need(0 <= now()-go < 2*NS)
            raw = raw_front()
            pending = set()
            peers = _snapshot(raw,address,PROXY,None,pending)
            elapsed = now()-go
            samples.append([elapsed,len(peers),len(pending)])
            _need(0 <= elapsed < 2*NS)
            _need(watcher.count()==count and not watcher.watch(0))
            if prior is not None:
                _need(retained(prior,peers) and pending <= unproven)
            if not pending:
                # The original parser is mandatory. The normal independent
                # second snapshot and final pre-install checks still follow.
                proven = front(raw,address,PROXY)
                _need(proven==peers and 0 <= now()-go < 2*NS)
                return proven
            prior,unproven = peers,pending
            _need(index < 7 and 0 <= now()-go < 2*NS-80_000_000)
            _need(not watcher.watch(80))
        raise AssertionError("unresolved")
    except Exception as exc:
        exc.front_history = samples
        raise
