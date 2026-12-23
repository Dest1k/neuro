"""Offline additions to the GPU0 trial. No driver calls or changes to guard limits."""


def _once(source, old, new):
    if source.count(old) != 1:
        raise ValueError("unexpected trial source")
    return source.replace(old, new)


def instrument(board, fault):
    """Preserve the rejected sample only on the exception path, before re-raising."""
    anchor = '            exc.checked_phase = mode'
    if board.count('"thermal", gpu=i)') != 1 or 'free, temp, flags, pids, mw, util' not in board:
        raise ValueError("unexpected thermal sample")
    board = _once(board, anchor, '''            if exc.args == ("thermal",):
                card = cards[exc.details["gpu"]]
                exc.details.update(temp_c=card[1], thermal_flags=card[2])
''' + anchor)
    limits = '_LIMITS.update(current_gpu=3, max_gpu=3, worker_gpu=3, finished=1)'
    fault = _once(fault, limits, limits + '\n_LIMITS.update(temp_c=2**32-1, thermal_flags=96)')
    return board, fault


def active_progress(rows, resumes, first_seq, last_seq, cutoff_ns):
    """Match the audit interval after the rank's first confirmed completion.

    Frames in one active phase have consecutive per-rank sequence numbers.
    The full replay still validates them, the permits, gaps and the prior drain.
    """
    edges = [done for seq, (_, done) in resumes.items() if first_seq <= seq <= last_seq]
    if not edges:
        return False
    if len(edges) != 1:
        raise ValueError("ambiguous active phase")
    active = [tiles for t, tiles, duty in rows if edges[0] <= t < cutoff_ns and duty == 1000]
    return len(active) >= 2 and active[-1] > active[0]
