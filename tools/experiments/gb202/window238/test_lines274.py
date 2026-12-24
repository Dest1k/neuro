# SPDX-License-Identifier: MIT
"""Offline replay of PHASE272 and synthetic byte boundaries for LINES274."""
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch, Mock

from position_cost import position_cost
import lines274 as lines

PREFIX = b'socket cgroupv2 level 2 '
LINE = PREFIX + b'"dummy" counter return\n'
RAW = LINE * 10
SOURCE = "create table ip neuroprobe269\n" + RAW.decode()
ROWS = json.loads(Path(__file__).with_name("phase272-relative.json").read_bytes())["result"]["rows"]


class Positions(unittest.TestCase):
    def test_paired(self):
        self.assertEqual(position_cost(ROWS), dict(
            ab=(6508448, 5479708, -21481944), ba=(42198125, 43249548, 34433492),
            repeat=(41872212, 33579123, 30114348),
            positions=(222091514, 219088761, 185347416, 226282231)))

    def test_invalid(self):
        for changed in (dict(mode="library"), dict(matched=1), dict(matched=False),
                        dict(listed_ns=True), dict(match_ns=-1), dict(match_ns=2**63)):
            with self.assertRaises(ValueError):
                position_cost([dict(ROWS[0], **changed), *ROWS[1:]])
        with self.assertRaises(ValueError):
            position_cost(ROWS[1:])


class Lines(unittest.TestCase):
    def test_exact_and_ambiguous(self):
        positions = [len(PREFIX)+i*len(LINE) for i in range(10)]
        for hidden in range(11):
            ends = [1] + positions[hidden:] + [len(RAW)]
            stamps = [(v, t*9) for t, v in enumerate(ends)]
            spans = lines.gaps(RAW, stamps)
            self.assertEqual(spans["unresolved"], hidden)
            self.assertEqual(spans["observed_ns"], [9]*(10-hidden))
            self.assertEqual(sum(spans["observed_ns"])+spans["other_ns"], stamps[-1][1])
        chunk = lines.gaps(RAW, [(len(RAW),500)])
        self.assertEqual((chunk["observed_ns"],chunk["unresolved"]), ([],10))
        for off in (-1, 1):
            partial = lines.gaps(RAW, [(len(PREFIX)+off,1), (len(RAW),9)])
            self.assertEqual((partial["unresolved"],partial["other_ns"]), (10,8))

    def test_bad_trace(self):
        for items in ([], [(1,3)], [(1,1),(len(RAW),0)], [(1,0),(1,3),(len(RAW),4)]):
            with self.assertRaises(ValueError):
                lines.gaps(RAW, items)
        with self.assertRaises(ValueError):
            lines.gaps(LINE, [(len(LINE),4)])

    def test_detached_only(self):
        with patch.object(lines.os, "readlink", return_value="net:[1]"), \
                patch.object(lines, "_sample") as sample:
            with self.assertRaises(ValueError):
                lines.measure(SOURCE,None,original_netns="net:[1]",min_remaining_ms=30000)
            sample.assert_not_called()

    def test_complete_match_and_stop_on_error(self):
        fake = (sys.executable,"-IBS","-c",f"print({RAW.decode()!r})")
        for valid in (True,False):
            check = Mock(return_value=valid)
            with patch.object(lines.os,"readlink",return_value="net:[2]"), \
                    patch.object(lines,"PLAIN",fake):
                result = lines.measure(SOURCE,check,original_netns="net:[1]",min_remaining_ms=30000)
            self.assertNotIn("dummy", str(result))
            self.assertEqual(check.call_count, 6 if valid else 1)
            check.assert_called_with(SOURCE,RAW.decode().strip(),min_remaining_ms=30000,version="1.0.9")
            for row in result["rows"]:
                if valid:
                    self.assertEqual(sum(row["observed_ns"])+row["other_ns"],
                                     row["last_data_ns"]-row["first_data_ns"])
                else:
                    self.assertNotIn("observed_ns",row)

    def test_bad_producer(self):
        for code in ("pass","print('x'*65537)","print('x');raise SystemExit(1)"):
            with patch.object(lines,"PLAIN",(sys.executable,"-IBS","-c",code)):
                with self.assertRaises((ValueError,RuntimeError)):
                    lines._sample(SOURCE, None, 30000)
