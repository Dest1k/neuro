# SPDX-License-Identifier: MIT
"""Offline compatibility of n=1 DELTA usage with whole generator outputs."""


def prefix_ranges(sizes, usages, *, final_usage=None, done=False):
    """Return inclusive output-count ranges at each counter, or None if unknown.

    The caller must bind a complete ordered ledger after collector merges to
    the same stream and generation. Include zero-size outputs. The initial
    role can report zero before any output is counted. Missing observations
    give no ranges. A final total is a separate consistency check, never an
    extra progress sample. No timing, text delivery or permission is inferred.
    """
    if sizes is None or usages is None or type(done) is not bool:
        return None
    boundaries = {0: (0, 0)}
    total = index = 0
    for index, size in enumerate(sizes, 1):
        if type(size) is not int or size < 0:
            return None
        total += size
        first = index if size else boundaries[total][0]
        boundaries[total] = (first, index)
    if not index:
        return None
    if done or final_usage is not None:
        if type(final_usage) is not int or final_usage != total:
            return None

    previous = 0
    ranges = []
    for count in usages:
        if type(count) is not int or count < previous or count not in boundaries:
            return None
        ranges.append(boundaries[count])
        previous = count
    return ranges or None
