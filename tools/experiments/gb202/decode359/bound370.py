# SPDX-License-Identifier: MIT
"""Offline rank checks on the original device records, before reduction."""
from uuid import UUID

if __package__:
    from .kernels359 import summarize
else:
    from kernels359 import summarize


def _gpu(row):
    value = row.get("uuid") if type(row) is dict else None
    if type(value) is str:
        try:
            return UUID(value.removeprefix("GPU-")).int or None
        except ValueError:
            pass
    return None


def summarize_bound(cards, *, expected, decode_ns, decode_error_ns, clock_id):
    """Compare with the operator's independent rank map for this decode.

    Both inputs use kernels359's rank keys, uuid and two context fields.
    Pass only original records from one verified capture. Never accept a
    precomputed joint row. The result describes device time only.
    """
    ranks = {"0", "1", "2", "3"}
    for entries in (cards, expected):
        if type(entries) is not dict or set(entries) - ranks:
            raise ValueError("expected rank map")
        # Check before filtering. Otherwise a bad rank could hide a duplicate.
        ids = [gpu for row in entries.values() if (gpu := _gpu(row)) is not None]
        if len(set(ids)) != len(ids):
            raise ValueError("ambiguous GPU mapping")
    checked, mismatches = {}, {}
    for rank, card in cards.items():
        ref = expected.get(rank)
        if not _gpu(ref) or _gpu(card) != _gpu(ref):
            mismatches[rank] = "unbound GPU"
        elif any(card.get(field) != ref.get(field)
                 for field in ("decode_context", "kraken_context")):
            mismatches[rank] = "unbound context"
        else:
            checked[rank] = card
    result = summarize(checked, decode_ns=decode_ns,
                       decode_error_ns=decode_error_ns, clock_id=clock_id)
    result["unknown"].update(mismatches)
    return result
