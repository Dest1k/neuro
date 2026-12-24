# SPDX-License-Identifier: MIT
"""Offline, single-owner progress predicate. No waiting, ACK reads or authorization."""
from pathlib import PurePath

if __package__:
    from .advance import advance
    from .fragments import fragments
else:
    from advance import advance
    from fragments import fragments


RANKS = ("0", "1", "2", "3")


class RankPass:
    """One instance per HOLD ticket. Its owner still checks ready/current and stop."""

    def __init__(self, outputs, edge, parse, read):
        if type(edge) is not int or edge < 0 or tuple(outputs) != RANKS:
            raise ValueError("unbound progress pass")
        paths = tuple(outputs[key] for key in RANKS)
        if not all(isinstance(p, PurePath) and p.name == "output" and p.parent.name == key
                   and ".." not in p.parts for key, p in zip(RANKS, paths, strict=True)):
            raise ValueError("wrong rank path")
        if len({p.parent.parent for p in paths}) != 1:
            raise ValueError("mixed roots")
        self._paths = paths
        self._edge = edge
        self._parse = parse
        self._read = read
        self._prior = {}
        self._key = None
        self._failed = False

    def stalled(self):
        if self._key is None or self._failed:
            raise ValueError("no stalled rank")
        return self._key

    def __call__(self):
        # A failed pass cannot be resumed with a partially advanced snapshot.
        if self._failed:
            raise ValueError("discard failed pass")
        self._failed = True
        self._key = None
        for key, path in zip(RANKS, self._paths, strict=True):
            raw, state = fragments(advance, self._parse, self._prior.get(key),
                                   self._read(path), self._edge)
            self._prior[key] = raw, state
            if self._key is None and (not raw.endswith(b"\n") or state[4] < 2):
                self._key = key
        self._failed = False
        return self._key is None
