# SPDX-License-Identifier: MIT
"""Read one authenticated worker's PROFILE212 and BINS248 rows offline."""
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

_spec = spec_from_file_location("report212", Path(__file__).resolve().parents[1] / "profile212/report.py")
_profile = module_from_spec(_spec)
_spec.loader.exec_module(_profile)

SITES = ("claim", "reserve", "finish", "other")
SYNC = ("file_sync", "directory_sync")
FIELDS = ("rewrite", *SYNC)


def _merged(parts):
    calls, totals, peaks, _ = zip(*parts)
    return sum(calls), sum(totals), max(peaks), 0


def parse(raw: bytes):
    """Return (flat inside rewrite, split inside rewrite, external sync by site)."""
    profile = _profile.parse(raw)
    lines = raw.splitlines()
    pos, = (i for i, line in enumerate(lines) if line.startswith(b"NPROF1 "))
    tagged, = (i for i, line in enumerate(lines) if line.startswith(b"NBINS248 "))
    columns = lines[tagged].split()
    if tagged != pos + 1 or columns[1:5] != lines[pos].split()[1:5]:
        raise ValueError("unpaired BINS248 interval or volume")
    split = {site: {} for site in SITES}
    external = {site: {} for site in SITES}
    expected = [(s, k, outside) for s in SITES for outside in (False, True)
                for k in (SYNC if outside else FIELDS)]
    for (site, field, outside), column in zip(expected, columns[5:], strict=True):
        name, values = column.split(b"=")
        key = f"{site}.{'external_' if outside else ''}{field}"
        if name != key.encode():
            raise ValueError("unexpected BINS248 key")
        calls, total, peak, overflow = map(_profile.number, values.split(b","))
        if overflow or not peak <= total <= calls * peak:
            raise ValueError("inconsistent BINS248 counter")
        (external if outside else split)[site][field] = (calls, total, peak, overflow)
    flat = {}
    for field in FIELDS:
        flat[field] = _merged([row[field] for row in split.values()])
        all_parts = [flat[field]]
        if field in SYNC:
            all_parts += [row[field] for row in external.values()]
        full = profile["timers"][field]
        if _merged(all_parts) != (full["calls"], full["total_ns"], full["peak_ns"], 0):
            raise ValueError("calls, total or maximum disagree with NPROF1")
    if any(sum(row[k][1] for k in SYNC) > row["rewrite"][1] for row in split.values()):
        raise ValueError("nested sync exceeds its rewrite")
    outside_ns = sum(row[k][1] for row in external.values() for k in SYNC)
    if flat["rewrite"][1] + outside_ns > profile["timers"]["loop"]["total_ns"]:
        raise ValueError("disjoint ledger intervals exceed loop")
    return flat, split, external
