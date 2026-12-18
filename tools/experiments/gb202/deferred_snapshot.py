"""Check an interim observation between a recorded deferral and a later return.

The observer can report a failed read alongside a fresh state dictionary.
The later return is evaluated independently. This pure check never authorizes
a run or decides whether any measurement can be credited.
"""


def deferred_snapshot_error(after, *, deferred_generation, restored_generation):
    """Return a reason for exclusion, or None for a consistent interim snapshot."""
    if type(after) is not dict:
        return "interim_incomplete"
    if "error" in after:
        return "interim_read_error"
    if set(after) != {"state", "stock_snapshot_match"} or after["stock_snapshot_match"] is not False:
        return "interim_inconsistent"

    state = after["state"]
    flags = {"active", "queued", "clients", "paused", "hold", "unknown"}
    if type(state) is not dict or set(state) != flags | {"engine", "miner", "unit", "gen"}:
        return "interim_incomplete"
    if any(type(state[key]) is not bool for key in flags):
        return "interim_incomplete"
    if any(type(state[key]) is not str or not state[key].strip() for key in ("engine", "miner", "unit")):
        return "interim_incomplete"

    generation = state["gen"]
    limits = deferred_generation, generation, restored_generation
    if not all(type(value) is int and value > 0 for value in limits):
        return "interim_generation"
    if not deferred_generation <= generation <= restored_generation:
        return "interim_generation"
    if state["engine"] != "ready" or state["hold"] or state["unknown"]:
        return "interim_inconsistent"

    # The compact interim reply has no detailed stock check. Its state must
    # explain why the observer could not yet take a settled stock snapshot.
    busy = state["active"] or state["queued"] or state["clients"] or state["paused"]
    if not busy and state["unit"] == "inactive" and state["miner"] == "running":
        return "interim_inconsistent"
    return None
