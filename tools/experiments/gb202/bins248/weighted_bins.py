# SPDX-License-Identifier: MIT
"""WEIGHT253. Sum disjoint ledger nanoseconds per counted tile across four ranks."""
from fractions import Fraction


def _keys(rows, kind, expected):
    if (type(rows) is not dict or len(rows) != len(expected)
            or any(type(k) is not kind or k not in expected for k in rows)):
        raise ValueError("unexpected rank or site mapping")


def weighted_bins(cards):
    """For each rank, receive (counted tiles, site totals in nanoseconds)."""
    site_order = ("claim", "reserve", "finish", "other")
    _keys(cards, int, range(4))

    tiles_by_rank = [0, 0, 0, 0]
    total_by_rank = [0, 0, 0, 0]
    site_sums = {site: [0] * 5 for site in site_order}

    for rank in range(4):
        entry = cards[rank]
        if type(entry) is not tuple or len(entry) != 2:
            raise ValueError("each card must be a (tiles, sites) tuple")
        tiles, sites = entry
        if type(tiles) is not int or tiles <= 0:
            raise ValueError("tiles must be a strictly positive integer")
        _keys(sites, str, site_order)

        tiles_by_rank[rank] = tiles
        for site in site_order:
            values = sites[site]
            if type(values) is not tuple or len(values) != 5:
                raise ValueError("each site value must be a five-item tuple")
            for index, value in enumerate(values):
                if type(value) is not int or value < 0:
                    raise ValueError("costs must be nonnegative integers")
                site_sums[site][index] += value
            total_by_rank[rank] += sum(values)

    total_tiles = sum(tiles_by_rank)

    sites_result = {}
    for site in site_order:
        sites_result[site] = tuple(
            Fraction(value, total_tiles) for value in site_sums[site]
        )

    mean = Fraction(sum(total_by_rank), total_tiles)

    worst = None
    worst_rank = 0
    for rank in range(4):
        value = Fraction(total_by_rank[rank], tiles_by_rank[rank])
        if worst is None or value > worst:
            worst = value
            worst_rank = rank

    return {
        "sites": sites_result,
        "mean": mean,
        "worst": worst,
        "rank": worst_rank,
    }


def from_outputs(outputs):
    """Read authenticated PROFILE212 + BINS248 bytes keyed by physical rank."""
    if __package__:
        from . import parse248
        from .journal_bins import journal_bins
    else:
        import parse248
        from journal_bins import journal_bins

    if type(outputs) is not dict:
        raise ValueError("expected worker outputs by rank")
    cards = {}
    for rank, raw in outputs.items():
        if type(raw) is not bytes:
            raise ValueError("expected bytes for each output")
        flat, split, external = parse248.parse(raw)
        sites = journal_bins(flat, split)
        for site in sites:
            sites[site] += tuple(external[site][kind][1] for kind in parse248.SYNC)
        # parse248 already ran profile212.report.parse and checked that both
        # headers have identical first_ns, last_ns, issued and counted tiles.
        row = next(line for line in raw.splitlines() if line.startswith(b"NPROF1 "))
        cards[rank] = int(row.split()[4]), sites
    return weighted_bins(cards)
