"""Use the existing per-process observer once per selected physical card."""


def bind_ranks(ranks, bindings, worker, until_ns):
    """Bind all parents before any child can open a CUDA context."""
    if type(ranks) is not tuple or ranks not in (
            ("0",), ("0", "1"), ("0", "1", "2", "3")):
        raise ValueError("unsupported physical ranks")
    if type(bindings) is not dict or tuple(bindings) != ranks:
        raise ValueError("incomplete or reordered rank bindings")
    parents, barriers, result = set(), set(), []
    for rank in ranks:
        trial, barrier, check = bindings[rank]
        pid = trial.parent.pid
        if type(pid) is not int or pid <= 1 or pid in parents or id(barrier) in barriers:
            raise ValueError("rank must own a distinct parent and exit barrier")
        parents.add(pid)
        barriers.add(id(barrier))
        result.append(worker(trial, barrier, until_ns, check))
    return tuple(result)


def _fault(reason, i):
    exc = RuntimeError(reason)
    exc.details = {"gpu": i}
    raise exc


def observe_ranks(workers, cards, inference, stock, at):
    """Check all four physical cards, including cards outside the experiment.

    The existing worker observer checks PID identity, process birth and absence.
    Its child always sees ordinal zero in its own single-device CUDA namespace.
    """
    if len(workers) not in (1, 2, 4) or len(cards) != 4 or len(inference) != 4:
        raise RuntimeError("incomplete telemetry")
    seen = {stock, *inference, *(w.trial.parent.pid for w in workers)}
    pids = []
    for i, card in enumerate(cards):
        owners = card[3]
        if len(owners) not in (1, 2) or owners.count(inference[i]) != 1:
            _fault("compute owner", i)
        pid = None
        if len(owners) == 2:
            pid = next(p for p in owners if p != inference[i])
            if i >= len(workers) or type(pid) is not int or pid <= 1 or pid in seen:
                _fault("foreign or returned compute context", i)
            seen.add(pid)
        pids.append(pid)
    for i, w in enumerate(workers):
        try:
            w.observe(pids[i], cards[i], at)
        except RuntimeError as exc:
            exc.details = {"gpu": i}
            raise


def retire_ranks(workers, now):
    """Request retirement for the whole measured group at one sample boundary."""
    if len(workers) not in (1, 2, 4):
        raise RuntimeError("unexpected command")
    for i, w in enumerate(workers):
        s = w.state
        if s["observed"] < 2 or s["absent"] or s["retire_ns"] is not None:
            _fault("compute owner", i)
    for w in workers:
        w.state["retire_ns"] = now
