"""Offline timing breakdown for one rank after verified LIVE19 replay."""


def resume_cost(result, rank):
    """Separate the first completed batch from subsequent local completions.

    Use worker perf_counter timestamps only. The first progress sample may
    already cover many completions. NDRAIN2 gives the two cumulative totals.
    This diagnostic does not establish unique work or pool acceptance.
    """
    hold, resume, final = result["phases"][2:5]
    before, work, after = (phase["workers"][rank] for phase in (hold, resume, final))
    settled = hold["request_end_ns"]
    grant = result["frames"][resume["frame"]]["start_ns"]
    admitted, first = work["first_admitted_ns"], work["first_done_ns"]
    last = after["done_ns"]
    marks = (before["done_ns"], settled, grant, admitted, first, last)
    if (any(type(t) is not int or t <= 0 for t in marks)
            or not marks[0] <= settled <= grant <= admitted < first <= last
            or work["previous_done_ns"] != marks[0]):
        raise ValueError("disconnected worker timeline")

    completed, tiles = result["workers"][rank]["counters"][1:3]
    start, stop = before["ack_tiles"], after["ack_tiles"]
    if (any(type(v) is not int or v < 0 for v in (completed, tiles, start, stop))
            or not 0 < start < stop == tiles or not completed or tiles % completed):
        raise ValueError("inconsistent completed work")
    batch = tiles // completed
    resumed, remainder = divmod(stop - start, batch)
    if remainder or (resumed == 1) != (first == last):
        raise ValueError("batch boundary or duration mismatch")

    return dict(settled_to_grant_ns=grant-settled,
                grant_to_admit_ns=admitted-grant,
                first_batch_ns=first-admitted,
                settled_to_first_ns=first-settled,
                resumed_batches=resumed,
                later_batches=resumed-1,
                later_tiles=(resumed-1)*batch,
                later_ns=last-first)
