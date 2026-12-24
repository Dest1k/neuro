# SPDX-License-Identifier: MIT
"""Offline accounting of non-overlapping ledger time by call site."""


def _counter(value):
    if type(value) is not tuple or len(value) != 4:
        raise ValueError("counter must be a four-item tuple")
    calls, total_ns, max_ns, overflow = value
    limit = (1 << 64) - 1

    for field in (calls, total_ns, max_ns, overflow):
        if type(field) is not int:
            raise ValueError("counter fields must be integers")
        if field < 0 or field > limit:
            raise ValueError("counter fields must fit in uint64")

    if overflow != 0:
        raise ValueError("overflow must be zero")
    if calls == 0:
        if total_ns != 0 or max_ns != 0:
            raise ValueError("a zero-call counter must have zero time")
    elif not (max_ns <= total_ns <= calls * max_ns):
        raise ValueError("counter time bounds are inconsistent")

    return calls, total_ns, max_ns, overflow


def journal_bins(flat, split):
    """Partition only rewrite and its nested syncs. External work stays separate."""
    counter_keys = ("rewrite", "file_sync", "directory_sync")
    site_keys = ("claim", "reserve", "finish", "other")

    if type(flat) is not dict or set(flat) != set(counter_keys):
        raise ValueError("flat must have exactly the three counter keys")
    flat_values = {}
    for key in counter_keys:
        flat_values[key] = _counter(flat[key])

    if (flat_values["file_sync"][1] + flat_values["directory_sync"][1]
            > flat_values["rewrite"][1]):
        raise ValueError("sync totals exceed rewrite total")

    if type(split) is not dict or set(split) != set(site_keys):
        raise ValueError("split must have exactly the four call-site keys")

    site_values = {}
    for site in site_keys:
        block = split[site]
        if type(block) is not dict or set(block) != set(counter_keys):
            raise ValueError("each call site must have exactly the three counter keys")
        values = {}
        for key in counter_keys:
            values[key] = _counter(block[key])
        if values["file_sync"][1] + values["directory_sync"][1] > values["rewrite"][1]:
            raise ValueError("sync totals exceed rewrite total at a call site")
        site_values[site] = values

    for key in counter_keys:
        calls_sum = 0
        total_sum = 0
        max_seen = 0
        for site in site_keys:
            value = site_values[site][key]
            calls_sum += value[0]
            total_sum += value[1]
            if value[2] > max_seen:
                max_seen = value[2]
        if (calls_sum != flat_values[key][0] or
                total_sum != flat_values[key][1] or
                max_seen != flat_values[key][2]):
            raise ValueError("call-site counters do not sum to flat")

    result = {}
    for site in site_keys:
        rewrite_ns = site_values[site]["rewrite"][1]
        file_ns = site_values[site]["file_sync"][1]
        directory_ns = site_values[site]["directory_sync"][1]
        result[site] = (rewrite_ns - file_ns - directory_ns, file_ns, directory_ns)
    return result
