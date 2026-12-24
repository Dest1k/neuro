# SPDX-License-Identifier: MIT
"""Differential checks for one-pass reconstruction in four-rank windows."""
import ast
from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path
import unittest

if __package__:
    from .four_commands import four_commands
else:
    from four_commands import four_commands


B56 = os.environ.get("WINDOW238_B56")
DRAIN = "baf05abf01b79a11467499499ac00e3b00f1c4e73330cf90f93500850f483592"
REPORT = "47dd9aacca8f66ae040159083f8d003d3b465cecf96765d62a98f10c7b42bf27"
LIMIT = (1 << 63) - 1


def pinned(path, digest):
    raw = path.read_bytes()
    if sha256(raw).hexdigest() != digest:
        raise ValueError("unexpected command fixture")
    return raw


def reference(path):
    # The checked-in fleet_drain and the DELTA291 copy have the same digest.
    # Load these three pure functions without executing any module-level code.
    tree = ast.parse(pinned(path, DRAIN))
    names = {"_ns", "_check", "_commands"}
    nodes = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name in names]
    if len(nodes) != 3 or {n.name for n in nodes} != names:
        raise ValueError("missing reference code")
    namespace = {"__builtins__": dict(ValueError=ValueError, int=int, type=type)}
    exec(compile(ast.Module(nodes, []), "<commands-only>", "exec"), namespace)
    commands = namespace["_commands"]
    return lambda frames: tuple(commands(frames, i, str(i)) for i in range(4))


def sample(n=0):
    return dict(start_ns=2*n, end_ns=2*n+2, reason="extra field",
                duty=[0, 1000, 1, 999],
                sequences={"3": 5+n, "2": 1+n, "0": 17+n, "1": 100+n})


class Commands(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.old = staticmethod(reference(Path(__file__).resolve().parents[3] / "fleet_drain.py"))

    def reject(self, frames):
        with self.assertRaises(ValueError) as caught:
            four_commands(frames)
        self.assertFalse(caught.exception.args)

    def test_independent_sequences_and_input_unchanged(self):
        frames = [sample(i) for i in range(3)]
        frames[1]["duty"].reverse()
        before = deepcopy(frames)
        result = four_commands(frames)
        self.assertEqual(frames, before)
        self.assertIs(type(result), tuple)
        self.assertEqual(result, self.old(frames))
        for rank, (mapping, first) in enumerate(zip(result, (17, 100, 1, 5), strict=True)):
            self.assertIs(type(mapping), dict)
            self.assertEqual(list(mapping), list(range(first, first+3)))
            self.assertEqual(list(mapping.values()),
                             [(2*i, 2*i+2, row["duty"][rank]) for i, row in enumerate(frames)])

    def test_first_sequence_is_part_of_each_key(self):
        shifted = sample()
        shifted["sequences"]["2"] += 1
        self.assertNotEqual(four_commands([sample()]), four_commands([shifted]))
        self.assertEqual(four_commands([shifted]), self.old([shifted]))

    def test_zero_width_and_largest_valid_values(self):
        frames = [sample(i) for i in range(2)]
        for i, frame in enumerate(frames):
            frame.update(start_ns=LIMIT, end_ns=LIMIT, sequences=dict.fromkeys("0123", LIMIT-1+i))
        self.assertEqual(four_commands(frames), self.old(frames))
        self.assertEqual(four_commands(frames)[3][LIMIT], (LIMIT, LIMIT, 999))

    def test_invalid_times(self):
        for name, value in (("start_ns", -1), ("start_ns", 1), ("start_ns", 5),
                            ("start_ns", 2.0), ("end_ns", False), ("end_ns", 1),
                            ("end_ns", LIMIT+1)):
            frames = [sample(), sample(1)]
            frames[1][name] = value
            self.reject(frames)
            with self.assertRaises(ValueError):
                self.old(frames)

    def test_each_rank_rejects_bad_sequence_and_duty(self):
        for i in range(4):
            key = str(i)
            for bad in (False, 1.0, -1, 0, LIMIT+1):
                frame = sample()
                frame["sequences"][key] = bad
                self.reject([frame])
                with self.assertRaises(ValueError):
                    self.old([frame])
            for step in (0, 2):
                frames = [sample(), sample(1)]
                frames[1]["sequences"][key] = frames[0]["sequences"][key] + step
                self.reject(frames)
                with self.assertRaises(ValueError):
                    self.old(frames)
            for bad in (True, 1.0, -1, 1001, None):
                frame = sample()
                frame["duty"][i] = bad
                self.reject([frame])
                with self.assertRaises(ValueError):
                    self.old([frame])

    def test_malformed_structure(self):
        for bad in (None, [], [None], [{}], [dict(sample(), duty=[0]*3)],
                    [dict(sample(), sequences=dict.fromkeys("012", 1))],
                    [dict(sample(), sequences=dict.fromkeys((0, 1, 2, 3), 1))]):
            self.reject(bad)
        for key in ("start_ns", "end_ns", "sequences", "duty"):
            frame = sample()
            del frame[key]
            self.reject([frame])

    def test_stricter_four_rank_container_contract(self):
        # Four individual lookups tolerate extra data and tuple containers.
        # This specialized path requires exactly four entries of each kind.
        for frames in ((sample(),), [dict(sample(), duty=(0,)*4)], [dict(sample(), duty=[0]*5)],
                       [dict(sample(), sequences=dict.fromkeys("01234", 1))]):
            self.assertEqual(len(self.old(frames)), 4)
            self.reject(frames)


@unittest.skipUnless(B56, "set WINDOW238_B56 to the archived B56 directory")
class Archive(unittest.TestCase):
    def test_b56_full_history_and_prefixes(self):
        root = Path(B56) / "worker-preserved"
        old = reference(root / "worker25/fleet_drain.py")
        report = json.loads(pinned(root / "result.json", REPORT))
        frames = report["frames"]
        self.assertEqual(len(frames), 1328)
        hold, = (p for p in report["phases"] if p["name"] == "warm_hold")
        for size in (1, hold["frame"]+1, report["second"]["frame"]+1, len(frames)):
            prefix = frames[:size]
            expected = old(prefix)
            actual = four_commands(prefix)
            for row, original in zip(actual, expected, strict=True):
                self.assertEqual(list(row.items()), list(original.items()))
                self.assertEqual(len(row), size)
        # A late error on only the final rank must invalidate the whole result.
        frames[-1]["sequences"]["3"] -= 1
        for parse in (old, four_commands):
            with self.assertRaises(ValueError):
                parse(frames)


if __name__ == "__main__":
    unittest.main()
