# SPDX-License-Identifier: MIT
"""Use the existing bounded observation interval before cleanup of a closed window."""


def use_full_interval(source):
    anchor = "while _g3clock()<end and len(seen)<10:"
    if (source.count(anchor) != 1 or "end=_g3clock()+1_200_000_000" not in source
            or "    time.sleep(.025)" not in source):
        raise ValueError("observation budget changed")
    return source.replace(anchor, "while _g3clock()<end:")
