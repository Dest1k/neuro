"""LIVE19. Verify the file inventory of an already certified observation."""
import hashlib
import json
import re


def verify_retained(rows, audit, origin):
    """Check a successful observation before retaining its files. No I/O."""
    if not __debug__:
        raise RuntimeError("checks disabled")
    assert type(rows) is dict and type(audit) is dict
    required = {"start", "hold", "held", "spent", "unhold", "success", "restored"}
    assert required <= rows.keys() and rows["origin"] == origin
    assert not {"aborted", "cleanup-error", "observation-error",
                "client-fault", "verify-failed"} & rows.keys()
    expected = dict(origin["spec"])
    expected["mutex"] = hashlib.sha256(b"").hexdigest()
    for name, row in rows.items():
        assert type(name) is str and re.fullmatch(r"[a-z0-9][a-z0-9-]*", name)
        raw = json.dumps(row, sort_keys=name == "origin", allow_nan=False).encode()
        expected[name + ".json"] = hashlib.sha256(raw).hexdigest()
    assert audit == expected
    for name in ("start", "hold", "spent", "unhold"):
        assert rows[name]["origin"] == audit["origin.json"]
    assert rows["hold"]["t"][1] < rows["held"]["t"][1] < rows["spent"]["t"][1]
    hardware = rows["success"]["hardware"]
    duration = hardware["split_ns"]
    assert type(duration) is int and 0 < duration <= 250_000_000
    assert type(hardware["max_gap_ns"]) is int and 0 < hardware["max_gap_ns"] <= 250_000_000
    calls = hardware["intervals"]
    assert type(calls) is list and len(calls) == 26 and type(calls[0]) is int
    assert hardware["prehold_ns"] <= calls[0] <= hardware["held_ns"]
    for pair in calls[1:]:
        assert type(pair) is list and len(pair) == 2
        a, b = pair
        assert type(a) is type(b) is int and 0 <= a <= b <= duration
    return dict(audit)
