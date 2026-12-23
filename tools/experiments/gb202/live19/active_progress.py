"""When to run the existing full phase audit, using one rank's output snapshot."""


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
