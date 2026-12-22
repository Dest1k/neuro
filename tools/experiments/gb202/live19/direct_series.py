"""Check every observation before accepting consecutive pairs.

Both tables must come from the same observation. Pass only the intersection
of verified owners observed before and after the tables. No device or network IO.
"""
import re


def owners_verified(host_table, model_table, backend, container, readers, proxies, endpoint):
    if backend == container or readers & proxies or 0 in readers or 0 in proxies:
        return False
    local, engine = (backend, 30000), (container, 30000)
    incoming, outgoing = set(), set()
    listeners = [0, 0]
    for side, table in enumerate((host_table, model_table)):
        rows = table.splitlines()
        if not rows or rows[0].split()[:4] != ["sl", "local_address", "rem_address", "st"]:
            return False
        for line in rows[1:]:
            fields = line.split()
            if len(fields) < 10:
                return False
            state = fields[3]
            if state == "06":
                continue
            src, dst = map(endpoint, fields[1:3])
            receiving = src[1] == 30000 if side else src == local
            sending = not side and dst in (local, engine)
            if not (sending or receiving):
                continue
            if not re.fullmatch("[0-9A-Fa-f]{8}:[0-9A-Fa-f]{8}", fields[4]):
                return False
            inode = int(fields[9])
            if state == "0A" and receiving:
                if inode <= 0 or sending or (side and src[0] not in ("0.0.0.0", container)):
                    return False
                if not side and inode not in proxies:
                    return False
                listeners[side] += 1
                continue
            if state not in ("01", "02", "03", "04", "05", "07", "08", "09", "0B", "0C"):
                return False
            if sending:
                if inode <= 0 or inode not in (readers if dst == local else proxies):
                    return False
                if (dst, src) in outgoing:
                    return False
                outgoing.add((dst, src))
            if receiving:
                if (state == "01" and inode <= 0) or (src, dst) in incoming:
                    return False
                incoming.add((src, dst))
    return listeners == [1, 1] and incoming <= outgoing


def paired_window48(sample, now_ns):
    """Only verified transitions may precede the final pair of observations."""
    begin = now_ns()
    run = 0
    history = []
    for _ in range(8):
        if now_ns() - begin >= 250_000_000:
            break
        status = sample()
        elapsed = now_ns() - begin
        history.append((status, elapsed))
        if not 0 <= elapsed < 250_000_000:
            break
        if status not in ("paired", "transition", "unmatched", "receive-queue"):
            break
        run = run + 1 if status == "paired" else 0
        if run == 2:
            return True, history
    return False, history


def rejected_pairs48(reads, interim_ns, until_ns, decision_ns):
    """Describe a failed paired_window48 from the pre-body check, without I/O.

    Retain the first terminal condition in the same order as the sampler.
    Elapsed samples are MONOTONIC offsets. Absolute stamps use BOOTTIME.
    Capture decision_ns on rejection, before client teardown. A sender status
    records failed ownership verification, including ambiguous observations.
    """
    if reads and not 0 <= reads[-1][1] < 250_000_000:
        cause = "sample-time"
    elif reads and reads[-1][0] not in ("paired", "transition", "unmatched", "receive-queue"):
        cause = "status"
    elif len(reads) == 8:
        cause = "exhausted"
    else:
        cause = "before-sample"
    fault = AssertionError("direct check before body")
    fault.mismatch = dict(field="direct", cause=cause, monotonic_ns=tuple(reads),
                          interim_ns=interim_ns, until_ns=until_ns,
                          decision_ns=decision_ns,
                          owner_unverified=bool(reads and reads[-1][0] == "sender"))
    return fault


def direct_idle(status):
    """Only queue occupancy permits another observation during the existing drain."""
    if status in ("receive-queue", "send-queue"):
        return False
    if status != "paired":
        fault = AssertionError("direct path before hold")
        fault.mismatch = dict(field="direct48", reason=status)
        raise fault
    return True
