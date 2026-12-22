"""Stock resume observations on the isolated side of the LIVE19 gateway.

The coordinator increments miner_generation before calling resume, including
when the same worker thaws. The operator checks service, process, birth,
group and GPU layout separately. No function here grants GPU access.
"""


def resume_sequence(value, floor):
    if type(value) is not int or type(floor) is not int or not 0 <= floor <= value:
        raise ValueError("stock resume counter")
    return value


def thaw_sample(status, floor):
    """Return the observed counter and whether the coordinator has settled."""
    seq = resume_sequence(status["miner_generation"], floor)
    if status["miner_error"] or status["miner_retry_attempt"]:
        raise ValueError("stock resume fault")
    label = status["srb_state"]
    paused = status["miner_paused"]
    mode = status["miner_pause_mode"]
    if paused is True and label == "paused" and mode in ("hot", "freeze"):
        return seq, False
    if paused is False and mode is None:
        if label == "starting":
            return seq, False
        if label in ("running", "paused"):
            return seq, True
    raise ValueError("inconsistent stock state")


def thaw_settled(first, last, left, right, demand):
    """Wait for a complete stable sample. Never rewrite a busy observation."""
    if any(type(x) is not int or x not in (0, 1, 2) for x in (left, right)):
        raise ValueError("bad group sample")
    if (demand["complete"] is not True or demand["busy"] is not False
            or demand["clients"] is not None
            or any(type(demand[k]) is not int or demand[k] != 0
                   for k in ("active", "queued", "unknown"))
            or type(demand["paused"]) is not bool
            or type(demand["frozen"]) is not int or demand["frozen"] not in (0, 1)):
        raise ValueError("incomplete or occupied drain")
    resume_sequence(last[0], first[0])
    return (first == last and last[1] is True and left == right == 0
            and not demand["paused"] and not demand["frozen"])
