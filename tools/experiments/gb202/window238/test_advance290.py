# SPDX-License-Identifier: MIT
"""Check the local pause counter against a complete progress parse.

Only the counter is cached. Resume records and the subsequent full audit
remain outside this comparison. The B55 test uses archived byte cuts,
which do not establish the sizes or timing of the original loop reads.
"""
import ast
from hashlib import sha256
import json
import os
from pathlib import Path
import unittest
from unittest.mock import Mock

if __package__:
    from .advance import advance
else:
    from advance import advance


B55 = os.environ.get("WINDOW238_B55")
PROGRESS = "dcfd63f01ca947186af40ceb895728f46a789f83ae6b1f9389b697ee327a3605"
REQUIRE = "09bbdcce66f45d3f6a73af15d6af1dce8638a9ebeae035422ecfe4aa53b10ed9"
REPORT = "b11f6f0d9c02faedb6d5faf8544a114dbacbdf0476378e95a19c8ea61d671803"


def pinned(path, digest):
    raw = path.read_bytes()
    if sha256(raw).hexdigest() != digest:
        raise ValueError("unexpected progress fixture")
    return raw


def parser(folder):
    # Extract the two pure functions only. No imports or entry points.
    functions = []
    for file, pin, name in (("test_miner_loopback.py", REQUIRE, "require"),
                            ("verify_fleet_window.py", PROGRESS, "_progress")):
        tree = ast.parse(pinned(folder / file, pin))
        fn, = (n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == name)
        functions.append(fn)
    scope = {"__builtins__": dict(ValueError=ValueError, map=map, int=int, len=len, all=all)}
    exec(compile(ast.Module(functions, []), "<progress-only>", "exec"), scope)
    return lambda raw: scope["_progress"](raw, {})


def full(parse, raw, edge):
    rows = parse(raw)
    stamp, tiles = rows[-1][:2] if rows else (None, None)
    return raw, edge, stamp, tiles, sum(t >= edge for t, _, _ in rows)


class Advance(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.parse = staticmethod(parser(Path(__file__).resolve().parents[3]))

    def test_exact_suffix_and_no_rows(self):
        parse = Mock(side_effect=self.parse)
        raw = b""
        state = None
        for added, last in (
            (b"", (None, None, 0)),
            (b"ignored\n", (None, None, 0)),
            (b"NPROG1 7 11 1000\nNPROG1 8 11 0\n", (8, 11, 1)),
            (b"", (8, 11, 1)),
            (b"NRESUME1 9 10 11 12\n", (8, 11, 1)),
            (b"NPROG1 9 11 0\nNPROG1 12 13 -2\n", (12, 13, 3)),
        ):
            raw += added
            state = advance(parse, state, raw, 8)
            self.assertEqual(state, (raw, 8, *last))
            self.assertEqual(state, full(self.parse, raw, 8))
            parse.assert_called_once_with(added)
            parse.reset_mock()

    def test_unfinished_record_is_replaced(self):
        parse = Mock(side_effect=self.parse)
        prefix = b"NPROG1 10 100 0\n"
        state = advance(parse, None, prefix, 10)
        # A partial duty is valid as a standalone integer. Completing it
        # must reparse the whole input, without counting the record twice.
        raw = prefix + b"NPROG1 11 100 1"
        state = advance(parse, state, raw, 10)
        self.assertEqual(state, (raw, 10, 11, 100, 2))
        parse.reset_mock()
        raw += b"000\nNPROG1 12 101 0\n"
        self.assertEqual(advance(parse, state, raw, 10), (raw, 10, 12, 101, 3))
        parse.assert_called_once_with(raw)
        for tail in (b"NPROG1 11", b"NPROG1 11 100", b"00x\n", b"001\n"):
            with self.assertRaises(ValueError):
                advance(self.parse, state, state[0] + tail, 10)

    def test_each_byte_prefix(self):
        stream = (b"NPROG1 1 0 -1\r\nNRESUME1 0 1 2 3\n"
                  b"NPROG1 10 9 0\nother\nNPROG1 11 10 1000\nNPROG1 40 11 -2")
        for edge in (0, 1, 10, 11, 40, 41):
            state = None
            for i in range(len(stream) + 1):
                raw = stream[:i]
                try:
                    expected = full(self.parse, raw, edge)
                except ValueError:
                    # Each invalid prefix is a separate rejection test.
                    with self.assertRaises(ValueError):
                        advance(self.parse, state, raw, edge)
                else:
                    state = advance(self.parse, state, raw, edge)
                    self.assertEqual(state, expected)

    def test_monotonic_across_blocks(self):
        raw = b"NPROG1 9 19 1\nNPROG1 10 20 1\n"
        state = advance(self.parse, None, raw, 11)
        for first in (b"9 21 0", b"10 20 0", b"11 19 0"):
            suffix = b"other\nNPROG1 " + first + b"\nNPROG1 12 25 0\n"
            self.assertEqual(len(self.parse(suffix)), 2)
            with self.assertRaises(ValueError):
                full(self.parse, raw + suffix, 11)
            with self.assertRaises(ValueError) as caught:
                advance(self.parse, state, raw + suffix, 11)
            self.assertFalse(caught.exception.args)

    def test_edge_prefix_and_types_checked_before_parse(self):
        raw = b"NPROG1 7 10 2\n"
        state = advance(self.parse, None, raw, 7)
        parse = Mock(side_effect=AssertionError("unexpected parse"))
        for bad, edge in ((raw, 8), (raw, 7.0), (raw[:-1], 7), (b"", 7),
                          (raw.replace(b" 10 ", b" 11 ") + b"more\n", 7),
                          (bytearray(raw), 7), (memoryview(raw), 7)):
            with self.assertRaises(ValueError) as caught:
                advance(parse, state, bad, edge)
            self.assertFalse(caught.exception.args)
        for edge in (-1, True, 0.0, None):
            with self.assertRaises(ValueError):
                advance(parse, None, raw, edge)
        parse.assert_not_called()
        self.assertEqual(advance(self.parse, None, raw, 8)[4], 0)

    def test_parse_exceptions_propagate(self):
        for raw in (b"NPROG1 5 0 0", b"NPROG1 5 0 0\n"):
            state = advance(self.parse, None, raw, 5)
            error = RuntimeError("parse failed")
            with self.assertRaises(RuntimeError) as caught:
                advance(Mock(side_effect=error), state, raw + b"\n", 5)
            self.assertIs(caught.exception, error)


@unittest.skipUnless(B55, "set WINDOW238_B55 to the local B55 directory")
class Archive(unittest.TestCase):
    def test_four_outputs_both_edges(self):
        root = Path(B55) / "worker-preserved"
        parse = parser(root / "worker25")
        report = json.loads(pinned(root / "result.json", REPORT))
        hold, = (p for p in report["phases"] if p["name"] == "warm_hold")
        for phase in (hold, report["second"]):
            edge = max(r["ack_ns"] for r in phase["reads"].values())
            for key in ("0", "1", "2", "3"):
                raw = pinned(root / key / "output", report["output_sha256"][key])
                offset = phase["reads"][key]["end_offset"]
                self.assertEqual(raw[offset-1:offset], b"\n")
                # Start with the acknowledged prefix, then replay complete
                # lines through the first two qualifying samples and the tail.
                state = advance(parse, None, raw[:offset], edge)
                self.assertEqual(state, full(parse, raw[:offset], edge))
                self.assertEqual(state[4], 0)
                for line in raw[offset:].splitlines(keepends=True):
                    offset += len(line)
                    state = advance(parse, state, raw[:offset], edge)
                    self.assertEqual(state, full(parse, raw[:offset], edge))
                    if state[4] >= 2:
                        break
                self.assertEqual(state[4], 2)
                state = advance(parse, state, raw, edge)
                self.assertEqual(state, full(parse, raw, edge))
                self.assertGreater(state[4], 2)


if __name__ == "__main__":
    unittest.main()
