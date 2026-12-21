"""Offline completeness check for one pinned VERIFY15 observation.

This checks the two direct-path histories and their enclosing read. The
operator still checks identity, access policy, generations, hardware, counter
continuity and pending work independently. There is no release or launch path.
"""
from hashlib import sha256
import json

from verify_service import require_observation


def _unique(items):
    result = dict(items)
    if len(result) != len(items):
        raise ValueError("duplicate observation field")
    return result


def review_history(raw, expected_sha256, *, runtime):
    """Return both sample counts. The digest must come from the sealed record."""
    if type(raw) is not bytes or sha256(raw).hexdigest() != expected_sha256:
        raise ValueError("different observation")
    try:
        data = json.loads(raw, object_pairs_hook=_unique)["data"]
        if "fault" in data or "frames" in data or "remaining" in data:
            raise ValueError("interrupted observation")
        for key in ("locked", "services", "independent", "missing", "missing_end",
                    "stable", "released"):
            if data[key] is not True:
                raise ValueError("incomplete service check")
        for key in ("holders", "end_holders"):
            counts = data[key]
            if (counts != {"holders": 0, "maps": 0, "runners": 0}
                    or any(type(n) is not int for n in counts.values())):
                raise ValueError("unresolved holders")

        series = ("direct_history", "direct_owners", "direct_flags")
        if any(type(data[k]) is not list or len(data[k]) != 2 for k in series):
            raise ValueError("two complete observations required")
        lengths = []
        last = data["begin"]
        if type(last) is not int or last <= 0:
            raise ValueError("missing start")
        for index, name in enumerate(("first", "second")):
            reads, owners, flags = (data[key][index] for key in series)
            row = data[name]
            engine = row["engine"]
            if engine["complete"] is not True or type(engine["unknown"]) is not int:
                raise ValueError("incomplete engine evidence")
            for c in (row["coord"], row["coord_end"]):
                if (type(c["unknown"]) is not int or type(c["generation"]) is not int
                        or not all(c[k] is True for k in ("ready", "gpu_known", "no_hold"))):
                    raise ValueError("incomplete coordinator evidence")
            sample = dict(row, reads=reads, owners=owners, runtime=runtime)
            if (data[name + "_direct"] != "paired"
                    or require_observation(sample, flags) != "paired"):
                raise ValueError("incomplete direct path")
            for edge in (row["left"], row["right"]):
                if edge["open"] is not True or type(edge["at"]) is not int or edge["at"] <= last:
                    raise ValueError("invalid observation boundary")
                last = edge["at"]
            lengths.append(len(reads))
        final = data["final"]
        if (final["open"] is not True or type(final["at"]) is not int
                or type(data["end"]) is not int or not last < final["at"] <= data["end"]):
            raise ValueError("missing final boundary")
        return tuple(lengths)
    except (KeyError, TypeError, IndexError, AttributeError) as exc:
        raise ValueError("malformed history") from exc
