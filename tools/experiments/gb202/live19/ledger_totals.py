"""Reconcile a closed LIVE19 checkpoint for one fresh local job."""
from struct import Struct


_SUFFIX = Struct("<I7Q")
_MAX = (1 << 64) - 1
_SLOTS = 64


def reconcile(f, *, tag, retired_series, tail_misses, tail_accepted, tail_cancelled,
              attempts, receipts, cancelled=None) -> dict:
    """Read the remaining body after the caller validates the digest, job,
    consecutive series and terminal hot prefix. The frame digest is outside f.
    Raise ValueError if the checkpoint cannot confirm the worker totals.
    """
    counts = (retired_series, tail_misses, tail_accepted, tail_cancelled, attempts, receipts)
    if cancelled is not None:
        counts += (cancelled,)
    if any(type(x) is not int or not 0 <= x <= _MAX for x in counts):
        raise ValueError("invalid ledger or worker count")
    if retired_series > _MAX // _SLOTS or tail_misses + tail_accepted + tail_cancelled >= _SLOTS:
        raise ValueError("invalid retired series count or hot prefix")
    if type(tag) is not int or tag not in (1, 4):
        raise ValueError("expected a hot checkpoint")

    misses = accepted = cancellations = 0
    if tag == 1:
        if retired_series or f.read(1):
            raise ValueError("legacy checkpoint has unclassified history or trailing data")
    else:
        raw = f.read(_SUFFIX.size + 1)
        if len(raw) != _SUFFIX.size or not retired_series:
            raise ValueError("invalid folded suffix")
        pages, misses, accepted, cancellations, rejected, discarded, interrupted, errors = _SUFFIX.unpack(raw)
        if pages or rejected or discarded or interrupted or errors:
            raise ValueError("cold pages or excluded outcomes in local run")
        if misses + accepted + cancellations != retired_series * _SLOTS:
            raise ValueError("incomplete or overlapping folded series")

    misses += tail_misses
    accepted += tail_accepted
    cancellations += tail_cancelled
    if (misses + accepted != attempts or accepted != receipts
            or cancelled is not None and cancellations != cancelled):
        raise ValueError("worker totals differ from the ledger")
    return dict(misses=misses, accepted=accepted, cancelled=cancellations, attempts=attempts)
