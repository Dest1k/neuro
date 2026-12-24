# SPDX-License-Identifier: MIT
"""Preserve MARGINS280 field order for callers with all four deadlines.

B52 establishes that the positive frame starts after the fresh check.
For incomplete evidence call frame_margins directly. Neither API grants work.
"""
if __package__:
    from .frame_margins import frame_margins
else:
    from frame_margins import frame_margins


def margins(hold, frame, fresh, until, writes):
    if until is None:
        raise ValueError("use frame_margins for partial observations")
    checked = frame_margins(hold, fresh, frame, until, writes)
    old_order = (0, 2, 1, 3)
    return dict(rows=tuple(tuple(row[i] for i in old_order) for row in checked["rows"]),
                limiting=tuple(i for i, index in enumerate(old_order)
                               if index in checked["limiting_known"]),
                first_late=checked["first_late"], missing=checked["missing"])
