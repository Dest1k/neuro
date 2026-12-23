# SPDX-License-Identifier: MIT
"""Verify CUT138 folded counts. The trace establishes the interruption position."""
import argparse
import json
from pathlib import Path
import runpy


pair = runpy.run_path(str(Path(__file__).resolve().parents[1] / "burst137/journal_pair.py"))
checksum, need = pair["checksum"], pair["need"]


def verify(directory, b3, *, width, prefix):
    need(type(width) is int and width in (2, 4, 8, 16), "invalid CUT138 width")
    need(type(prefix) is int and 1 <= prefix < width, "invalid CUT138 prefix")
    remaining = width - prefix
    digests = pair["check_folded_pair"](directory, b3, scope=b"offline-cut138",
                                        cancelled=(1, remaining))
    return dict(sha256=digests, first=dict(completed=63, cancelled=1),
                second=dict(completed=64-remaining, cancelled=remaining),
                repeated_job=True, pool_acceptance_checked=False)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory")
    parser.add_argument("ledger_hash25")
    parser.add_argument("--width", required=True, type=int)
    parser.add_argument("--prefix", required=True, type=int)
    args = parser.parse_args()
    print(json.dumps(verify(args.directory, checksum(args.ledger_hash25),
                            width=args.width, prefix=args.prefix), sort_keys=True))
