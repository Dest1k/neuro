# SPDX-License-Identifier: MIT
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from frame_margins import frame_margins
from margins import margins


class AfterFresh(unittest.TestCase):
    def test_observed_dispatch(self):
        data = json.loads(Path(__file__).with_name("b52-relative.json").read_bytes())
        obs = data["margins_input"]
        obs["writes"] = tuple(map(tuple, obs["writes"]))
        checked = frame_margins(**obs)
        self.assertEqual(checked["rows"][-1], (164007867,121253438,187660991,None))
        self.assertEqual(checked["limiting_known"], (1,))
        self.assertIsNone(checked["first_late"])
        self.assertIs(checked["until_known"], False)
        self.assertEqual(checked["missing"], 0)
        with self.assertRaises(ValueError):
            margins(**obs)

    def test_missing_and_equality(self):
        for count in range(5):
            writes = tuple((k+4,k+5) for k in range(count))
            data = frame_margins(0, 2, 4, 6, writes)
            self.assertEqual(data["missing"], 4-count)
            self.assertEqual(data["first_late"], 1 if count > 1 else None)
            self.assertEqual(data["limiting_known"], (3,))
            self.assertTrue(data["until_known"])
            legacy = margins(0, 4, 2, 6, writes)
            self.assertEqual(legacy["first_late"], data["first_late"])
            self.assertEqual(legacy["rows"], tuple((h,b,a,u) for h,a,b,u in data["rows"]))

    def test_invalid_order(self):
        for bad in ((0,3,2,None,()), (0,1,3,None,((2,3),)), (0,1,3,True,()),
                    (0,1,3,None,((3,4),(3,5))), (0,1,3,None,((3,5),)*5)):
            with self.assertRaises(ValueError):
                frame_margins(*bad)
