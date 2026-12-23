"""Synchronous publication to one writer per GPU rank."""


def publish(ranks, writers, decision, epoch, begin, deadline, clock, close_all, *, before_write=None):
    """Publish one decision to every ordered rank or close the whole group once."""
    try:
        if type(ranks) is not tuple or ranks not in (
                ("0",), ("0", "1"), ("0", "1", "2", "3")):
            raise ValueError("unsupported ranks")
        if type(writers) is not dict or tuple(writers) != ranks:
            raise ValueError("writers must match ranks in order")
        bound = tuple(writers.items())
        if len({id(writer) for _, writer in bound}) != len(ranks):
            raise ValueError("writers must be distinct objects")
        if type(begin) is not int or type(deadline) is not int:
            raise ValueError("invalid time bounds")
        try:
            permille = decision.permille
            reason = decision.reason
        except AttributeError:
            raise ValueError("invalid decision") from None
        if type(permille) is not int or permille not in (0, 1000):
            raise ValueError("invalid decision permille")
        if type(reason) is not str:
            raise ValueError("invalid decision reason")

        sequences = {}
        writes = {}
        previous_hi = None
        for rank, writer in bound:
            lo = clock()
            if (type(lo) is not int or lo < begin or lo >= deadline
                    or (previous_hi is not None and lo < previous_hi)):
                raise ValueError("publication outside the time budget")
            if before_write is None:
                seq = writer.send(decision)
            else:
                with writer.prepare(decision) as commit:
                    seq = commit(0, before_write=lambda: before_write(rank))
            hi = clock()
            if (type(seq) is not int or seq <= 0 or type(hi) is not int
                    or hi < lo or hi >= deadline):
                raise ValueError("invalid publication result")
            if tuple(writers) != ranks or any(writers[k] is not w for k, w in bound):
                raise ValueError("writer changed during publication")
            sequences[rank] = seq
            writes[rank] = [lo, hi]
            previous_hi = hi

        return {
            "start_ns": begin,
            "end_ns": previous_hi,
            "reason": reason,
            "sequences": sequences,
            "writes": writes,
            "duty": [permille] * len(ranks),
            "epoch": epoch,
        }
    except BaseException:
        close_all()
        raise
