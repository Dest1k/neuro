# SPDX-License-Identifier: MIT
"""Offline sizing only. No timer changes, issuance or service operations."""
from dataclasses import replace

from tools.experiments.gb202.window238.timing import NS, Timing


def stopped_c_schedule(base: Timing, *, fence_ns: int, clear_ns: int,
                       start_to_api_ns: int, check_reply_ns: int, margin_ns: int) -> Timing:
    """Reserve serial recovery through a verified C reply before release.

    Inputs are upper bounds for the operation, including the worst reachable
    partial switch. Unknown or unbounded recovery cannot produce a schedule.
    Keep the timer allowance, guard intervals, stock and final checks intact.
    """
    bounds = (fence_ns, clear_ns, start_to_api_ns, check_reply_ns, margin_ns)
    if any(type(n) is not int or n <= 0 for n in bounds):
        raise ValueError("need a positive bound in ns for each recovery stage")
    seconds = (sum(bounds) + NS - 1) // NS
    return replace(base, rollback_s=max(base.rollback_s, seconds))
