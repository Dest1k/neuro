# SPDX-License-Identifier: MIT
"""Offline host diagnostics. Read only the four outputs of an already verified run."""
import hashlib
import json
from pathlib import Path
import re
import sys

TOP = ("grant_wait", "job_wait", "claim", "queue", "permission", "series",
       "reserve", "run_batch", "drain_finish", "confirmation", "settle")
PANEL = ("receive", "accept", "renew", "poll")
OTHER = ("loop", "panel", "refresh", "rewrite", "file_sync", "directory_sync",
         "prepare_zero_b", "winner_replay", "winner_compute", "winner_build",
         "winner_verify", "batch_resident", "batch_stage_alloc", "batch_clear",
         "batch_enqueue", "signal_upload", "noise_enqueue", "bt_upload",
         "fullk_enqueue", "batch_tail_scan", "batch_index_copy", "batch_sync",
         "winner_index_sync", "winner_download_sync")
FIELDS = frozenset(TOP + PANEL + OTHER)


def number(s):
    if not re.fullmatch(rb"[0-9]{1,20}", s) or int(s) >= 1 << 64:
        raise ValueError("invalid unsigned counter")
    return int(s)


def parse(raw):
    rows = [r for r in raw.splitlines() if r.startswith(b"NPROF1 ")]
    if len(rows) != 1:
        raise ValueError("expected exactly one final diagnostic row per card")
    columns = rows[0].split()
    start, end, issued, tiles = map(number, columns[1:5])
    if not (0 < start < end and 0 < tiles <= issued * 61440 and tiles % 61440 == 0):
        raise ValueError("no valid observed interval or completed volume")
    bins = {}
    for item in columns[5:]:
        key, value = item.split(b"=")
        name = key.decode("ascii")
        calls, total, peak, overflow = map(number, value.split(b","))
        if name in bins or overflow or not peak <= total <= peak * calls:
            raise ValueError("duplicate or inconsistent timer")
        bins[name] = dict(calls=calls, total_ns=total, peak_ns=peak)
    if bins.keys() != FIELDS:
        raise ValueError("unexpected set of timers")
    done = tiles // 61440
    span = end - start
    if not bins["loop"]["calls"] or not bins["batch_sync"]["calls"]:
        raise ValueError("missing issuer or CUDA observations")
    if bins["batch_enqueue"]["calls"] != issued:
        raise ValueError("panel count and issuance disagree")
    if any(v["total_ns"] > span for v in bins.values()):
        raise ValueError("stage longer than full interval")
    # Only sibling intervals are additive. GPU activity overlaps the host.
    def residual(parent, children):
        left = bins[parent]["total_ns"] - sum(bins[k]["total_ns"] for k in children)
        if left < 0:
            raise ValueError("invalid timer partition")
        return left

    top = {k: bins[k]["total_ns"] for k in TOP}
    top["other_loop"] = residual("loop", TOP)
    top["between_loops"] = span - bins["loop"]["total_ns"]
    return dict(first_ns=start, last_ns=end, span_ns=span, issued=issued, completed=done,
                us_per_completed=span / (1000 * done), timers=bins,
                disjoint_ns=top, panel_other_ns=residual("panel", PANEL))


def report(root):
    # The caller validates the operation, closure, accounting and replay.
    pins = json.loads((root / "preserved/wstop.json").read_bytes())["output_sha256"]
    if set(pins) != set("0123"):
        raise ValueError("expected four output bindings")
    cards = []
    for rank in "0123":
        path = root / "worker-preserved" / rank / "output"
        if path.is_symlink() or path.stat().st_size > 16 << 20:
            raise ValueError("invalid output")
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != pins[rank]:
            raise ValueError("output digest mismatch")
        cards.append(parse(raw))
    completed = sum(c["completed"] for c in cards)
    def per_attempt(values):
        return sum(values) / (completed * 1000)
    return dict(cards=cards, completed=completed,
                wall_us=per_attempt(c["span_ns"] for c in cards),
                disjoint_us={k: per_attempt(c["disjoint_ns"][k] for c in cards)
                             for k in cards[0]["disjoint_ns"]},
                inclusive_us={k: per_attempt(c["timers"][k]["total_ns"] for c in cards)
                              for k in sorted(FIELDS)})


if __name__ == "__main__":
    print(json.dumps(report(Path(sys.argv[1])), indent=2))
