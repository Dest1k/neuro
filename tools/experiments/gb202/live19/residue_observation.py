"""An open-service observation for file retirement only. Never a GPU gate."""


def classify_direct(reads, owners, paired):
    """Keep the original time limit and every ownership finding.

    An incomplete observation cannot establish an absent connection. Only
    file retirement can proceed separately, subject to all other checks.
    """
    if (type(paired) is not bool or not 1 <= len(reads) <= 8
            or len(reads) != len(owners)):
        raise ValueError("missing observations")
    elapsed = streak = 0
    for (state, stamp), known in zip(reads, owners, strict=True):
        if (type(stamp) is not int or stamp < elapsed or elapsed >= 250_000_000
                or streak == 2):
            raise ValueError("inconsistent observation")
        if known is not True:
            raise ValueError("unverified owner or access")
        if state not in {"paired", "transition", "unmatched", "receive-queue"}:
            raise ValueError("unexpected direct path")
        elapsed = stamp
        streak = streak + 1 if state == "paired" else 0
    if paired != (streak == 2 and elapsed < 250_000_000):
        raise ValueError("inconsistent pairing")
    return "paired" if paired else "incomplete"


def check_service(row):
    """Check service facts independently of the direct-path timing result."""
    if not row["engine"]["complete"] or row["engine"]["unknown"] != 0:
        raise ValueError("engine state")
    if not all(c["ready"] and c["no_hold"] and c["gpu_known"] and not c["unknown"]
               and c["generation"] == row["runtime"]
               for c in (row["coord"], row["coord_end"])):
        raise ValueError("coordinator state")
    return classify_direct(row["reads"], row["owners"], row["paired"])
