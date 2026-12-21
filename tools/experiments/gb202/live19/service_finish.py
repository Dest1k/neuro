"""Separate read-only collection from the verdict on an open service."""
from verify_service import require_observation


def collect_service(out, sample, holders, gate, absent, stable):
    """Call only inside the existing lock after all entry guards have passed."""
    for key, read in (("first", sample), ("second", sample), ("end_holders", holders),
                      ("final", gate), ("missing_end", absent), ("stable", stable)):
        try:
            out[key] = read()
        except Exception as exc:
            # No repeat. A failing read never becomes a positive observation.
            out.setdefault("fault", "read failed")
            out.setdefault("read_errors", {})[key] = type(exc).__name__


def classify_service(out, runtime):
    """Keep both verdicts. The caller must still check the complete sealed record."""
    columns = ("direct_history", "direct_owners", "direct_flags")
    if any(type(out.get(k)) is not list or len(out[k]) != 2 for k in columns):
        out.setdefault("fault", "misaligned observations")
        return
    for i, label in enumerate(("first", "second")):
        try:
            reads, owners, flags = (out[k][i] for k in columns)
            row = dict(out[label], reads=reads, owners=owners, runtime=runtime)
            level = require_observation(row, flags)
            if level != "paired":
                raise ValueError("incomplete")
        except (KeyError, ValueError, TypeError, IndexError):
            level = "rejected"
        out[label + "_direct"] = level
