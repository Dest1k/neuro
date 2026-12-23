"""One LIVE19 pair, offline summaries only. No issuance, retries or service IO.

Use after verifying both operations, payloads, recovery and worker ledger.
The HTTP client uses BOOTTIME. All worker marks below use perf_counter_ns.
No timestamps from different clocks or different windows are subtracted.
"""
from statistics import median

from control_witness import delivered


def _ordered(*marks):
    if (any(type(x) is not int or x <= 0 for x in marks)
            or any(a > b for a, b in zip(marks, marks[1:]))):
        raise ValueError("invalid timeline")


def client_ns(report, *, expected=None):
    """Client-visible delays. Stream gaps are not model token intervals."""
    delivered(report, expected)
    start, interim, body, first, eof = (report[key + "_ns"] for key in
                                       ("start", "interim", "body", "content_first", "eof"))
    chunks = report["chunk_ns"]
    if not chunks or first not in chunks or len(chunks) != report["chunks"]:
        raise ValueError("incomplete stream")
    _ordered(start, report["headers_sent_ns"], interim, body, report["sent_ns"],
             report["headers_ns"], *chunks, report["done_ns"], report["body_end_ns"],
             eof, report["finish_ns"])
    gaps = [b - a for a, b in zip(chunks, chunks[1:])]
    return dict(to_continue=interim-start, continue_to_body=body-interim,
                first_content=first-start, body_to_content=first-body,
                to_done=report["done_ns"]-start, to_eof=eof-start,
                body_to_eof=eof-body, stream_gap_median=median(gaps) if gaps else None,
                stream_gap_max=max(gaps, default=None))


def compare_ns(baseline, shared):
    """Return one signed difference per duration, shared minus baseline."""
    left, right = client_ns(baseline), client_ns(shared)
    return {k: None if left[k] is None or v is None else v-left[k] for k, v in right.items()}


def handoff_ns(request, drain, read, settled, grant, resume):
    """Use one verified NDRAIN2 and the first NRESUME1 after a new grant.

    request is the RequestGate arrival, settled is the worker-side release
    of demand after verified delivery and engine idle. read is the ACK read.
    drain and resume are decoded by fleet_drain._record_bytes.
    """
    seen, admit, submit, done, ack = drain
    completed, first_admit, previous = resume
    _ordered(admit, submit, done, seen, ack)
    _ordered(request, seen, ack, read, settled, grant, first_admit, completed)
    if previous != done or completed <= done:
        raise ValueError("disconnected resume")
    return dict(outstanding_work=max(0, done-request), to_ack=ack-request,
                to_read=read-request, settled_to_grant=grant-settled,
                grant_to_first=completed-grant, settled_to_first=completed-settled)


def group_handoff_ns(rows, settled, grant, resume):
    """One verified continuous HOLD, per-request ACKs and one shared resume.

    The preceding transcript replay binds the generation and checks all
    heartbeat commands. Only request-caused HOLDs belong in rows.
    """
    if type(rows) is not list or not 1 <= len(rows) <= 8:
        raise ValueError("expected one to eight requests")
    if type(resume) not in (list, tuple) or len(resume) != 3:
        raise ValueError("expected one resume")
    results = []
    for row in rows:
        if type(row) is not tuple or len(row) != 3:
            raise ValueError("expected request, drain and read")
        request, drain, read = row
        if type(drain) not in (list, tuple) or len(drain) != 5:
            raise ValueError("expected five drain timestamps")
        result = handoff_ns(request, drain, read, settled, grant, resume)
        if results and (request < previous_read or tuple(drain[1:4]) != held_work):
            raise ValueError("overlapping handoffs or changed work during HOLD")
        previous_read, held_work = read, tuple(drain[1:4])
        results.append(result)
    return dict(first=results[0], to_ack_ns=tuple(r["to_ack"] for r in results),
                to_read_ns=tuple(r["to_read"] for r in results),
                held_ns=settled - rows[0][0])


def local_rates(checked_tiles, active_ns, elapsed_ns):
    """Count only independently verified unique tiles in the same interval."""
    _ordered(active_ns, elapsed_ns)
    if type(checked_tiles) is not int or checked_tiles < 0:
        raise ValueError("invalid work count")
    return dict(active_th_s=checked_tiles * 128 * 4096 / (active_ns * 1000),
                elapsed_th_s=checked_tiles * 128 * 4096 / (elapsed_ns * 1000))
