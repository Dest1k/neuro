# SPDX-License-Identifier: MIT
"""Summarize observation runs. Never infer continuous occupancy or grant permission."""


def thaw(rows):
    """Return idle index ranges with first thaw sighting and gateway-active sightings.

    Indices are zero-based, with both endpoints included. A missing thaw
    observation is None, even if a later separate idle run starts thawed.
    """
    if type(rows) is not list or not rows:
        raise ValueError
    start = first = None
    idle, overlap = [], []
    last = -1
    for i, row in enumerate(rows):
        if type(row) is not tuple or len(row) != 4 or any(
                type(n) is not int or not 0 <= n < 2**63 for n in row):
            raise ValueError
        stamp, active, controller, frozen = row
        if stamp <= last or frozen > 1:
            raise ValueError
        last = stamp
        if active and not frozen:
            overlap.append(i)
        if active or controller:
            if start is not None:
                idle.append((start, i-1, first))
                start = first = None
            continue
        if start is None:
            start = i
        if first is None and not frozen:
            first = i
    if start is not None:
        idle.append((start, len(rows)-1, first))
    return tuple(idle), tuple(overlap)
