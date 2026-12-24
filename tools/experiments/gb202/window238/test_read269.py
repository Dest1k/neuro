# SPDX-License-Identifier: MIT
"""Use local Python processes as fake producers. No network utilities."""
import sys
import unittest
from unittest.mock import patch, Mock

import read269


class Probe(unittest.TestCase):
    def test_isolation(self):
        with patch.object(read269.subprocess, "Popen") as start, patch.object(
                read269.os, "readlink", return_value="net:[1]"):
            for name, body, minimum in (("net:[1]", "create table ip neuroprobe269\n", 10),
                                        ("net:[2]", "other", 10),
                                        ("net:[2]", "create table ip neuroprobe269\n", 0)):
                with self.assertRaises(ValueError):
                    read269.measure(body, None, original_netns=name, min_remaining_ms=minimum)
            start.assert_not_called()

    def test_compare_every_read_and_suppress_output(self):
        def fake(label):
            return (sys.executable, "-IBS", "-c", f"print({label!r})")
        source = "create table ip neuroprobe269\n"
        with patch.object(read269, "ARGS", {k:fake(k+"-contents") for k in read269.ARGS}), \
                patch.object(read269.os, "readlink", return_value="net:[2]"):
            check = Mock(side_effect=lambda s, text, **kw: text == "plain-contents")
            rows = read269.measure(source, check, original_netns="net:[1]", min_remaining_ms=30000)
            self.assertEqual(len(rows), 13)
            self.assertEqual(check.call_count, 12)
            self.assertTrue(all(c.kwargs["min_remaining_ms"] == 30000 for c in check.call_args_list))
            self.assertNotIn("contents", str(rows))
            for row in rows[1:]:
                self.assertEqual(row["matched"], row["mode"] == "plain")
                self.assertLessEqual(row["launch_ns"], row["readable_ns"])
                self.assertLessEqual(row["readable_ns"], row["listed_ns"])
            rows = read269.measure(source, Mock(side_effect=ValueError),
                                   original_netns="net:[1]", min_remaining_ms=30000)
            self.assertEqual(len(rows), 2)
            self.assertFalse(rows[-1]["matched"])
