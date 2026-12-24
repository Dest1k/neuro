# SPDX-License-Identifier: MIT
def measure(parse, snapshots, clock):
    if not isinstance(snapshots, list) or not snapshots:
        raise ValueError("snapshots must be a nonempty list")
    for snapshot in snapshots:
        if not isinstance(snapshot, bytes):
            raise ValueError("each snapshot must be bytes")
    for index in range(1, len(snapshots)):
        if not snapshots[index].startswith(snapshots[index - 1]):
            raise ValueError("each snapshot must start with the previous snapshot")
    if not callable(parse) or not callable(clock):
        raise ValueError("parse and clock must be callable")

    last_tick = None

    def tick():
        nonlocal last_tick
        value = clock()
        if not isinstance(value, int) or isinstance(value, bool):
            raise ValueError("clock must return integer nanoseconds")
        if last_tick is not None and value < last_tick:
            raise ValueError("clock moved backward")
        last_tick = value
        return value

    full_results = []
    full_ns = []
    for snapshot in snapshots:
        begin = tick()
        result = parse(snapshot)
        end = tick()
        full_ns.append(end - begin)
        full_results.append(result)

    reuse_ns = []
    hits = 0
    previous_snapshot = None
    last_result = None

    for index, snapshot in enumerate(snapshots):
        begin = tick()
        if index == 0:
            result = parse(snapshot)
        elif snapshot == previous_snapshot:
            result = last_result
            hits += 1
        else:
            result = parse(snapshot)
        previous_snapshot = snapshot
        last_result = result
        end = tick()
        reuse_ns.append(end - begin)

        # This check is intentionally outside the second-pass timing.
        if result != full_results[index]:
            raise ValueError("second pass differs from the first pass")

    return {
        "full_ns": full_ns,
        "reuse_ns": reuse_ns,
        "hits": hits,
    }
