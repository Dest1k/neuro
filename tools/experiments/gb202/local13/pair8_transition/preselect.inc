def preselect(created):
    """Only a fresh, complete, strictly validated snapshot can finish selection."""
    start = now()
    samples = []

    def elapsed():
        stamp = now()
        _need(created <= start <= stamp < min(start + 8*NS, created + 13*NS))
        return stamp - start

    def transitions(raw):
        # A connection in setup or teardown invalidates the entire observation.
        # Check the other rows for hard failures even in a discarded sample.
        _need(type(raw) is str)
        counts, remaining, changed = {}, [], set()
        for row in raw.splitlines():
            cols = row.split()
            _need(len(cols) >= 5)
            state, rx, tx, local, remote = cols[:5]
            if local != address + ":30000" or state in ("LISTEN", "ESTAB", "TIME-WAIT"):
                remaining.append(row)
                continue
            if state not in ("SYN-RECV", "FIN-WAIT-1", "FIN-WAIT-2", "CLOSING",
                             "LAST-ACK", "CLOSE-WAIT"):
                samples.append([elapsed(), None, None, {"OTHER": 1}])
                raise ValueError("unexpected TCP state")
            _number(rx)
            _number(tx)
            host, _, port = remote.rpartition(":")
            peer = _ip(host), _number(port, 65535)
            _need(peer[1] > 0 and peer not in changed)
            changed.add(peer)
            owner = _field(cols[5:], "users", state != "CLOSE-WAIT")
            if owner is not None:
                match = re.fullmatch(r'\(\("[^"]+",pid=([0-9]+),fd=[0-9]+\)\)', owner)
                _need(match and _number(match[1]) == PROXY)
            counts[state] = counts.get(state, 0) + 1
        if counts:
            # Validation only. No filtered snapshot can reach front() or intake.
            checked = _snapshot("\n".join(remaining), address, PROXY, None, set())
            _need(changed.isdisjoint(checked))
        return counts

    try:
        for index in range(32):
            require_active()
            elapsed()
            raw = raw_front()
            require_active()
            counts = transitions(raw)
            if counts:
                require_active()
                age = elapsed()
                samples.append([age, None, None, counts])
            else:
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
