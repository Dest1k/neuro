# SPDX-License-Identifier: MIT
"""Offline replay and stub producers only, never load the real library."""
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch, Mock

from drain_cost import drain_cost
import phase272 as p

SOURCE = "create table ip neuroprobe269\n"


def stub(script):
    return sys.executable, "-IBS", "-c", script


def library():
    lib = Mock()
    lib.nft_ctx_new.return_value = 5
    lib.nft_ctx_buffer_error.return_value = 0
    lib.nft_ctx_buffer_output.return_value = 0
    lib.nft_run_cmd_from_buffer.return_value = 0
    lib.nft_ctx_get_error_buffer.return_value = b""
    lib.nft_ctx_get_output_buffer.return_value = b"contents"
    return lib


class Analysis(unittest.TestCase):
    def test_archive(self):
        rows = json.loads(Path(__file__).with_name("read269-relative.json").read_bytes())["rows"]
        self.assertEqual(len(rows), 13)
        for row in rows[1:]:
            before = row.copy()
            d = drain_cost(row)
            self.assertEqual(row, before)
            self.assertIs(d["matched"], row["mode"] == "plain")
            self.assertEqual((d["data"], d["drain"], d["reap"]), (None, None, None))
            self.assertEqual(d["launch"] + d["wait"] + d["tail"] + d["check"], d["total"])

    def test_intervals(self):
        row = dict(launch_ns=0, readable_ns=1, last_data_ns=4, eof_ns=4, listed_ns=9,
                   match_ns=2, matched=False)
        d = drain_cost(row)
        self.assertEqual((d["data"], d["drain"], d["reap"], d["total"]), (3, 0, 5, 11))
        for key in row:
            with self.assertRaises(ValueError):
                drain_cost({k:v for k,v in row.items() if k != key})
        for bad in (dict(matched=1), dict(launch_ns=False), dict(last_data_ns=5),
                    dict(readable_ns=7), dict(listed_ns=3), dict(match_ns=-1),
                    dict(eof_ns=1 << 63)):
            with self.assertRaises(ValueError):
                drain_cost(dict(row, **bad))


class Probe(unittest.TestCase):
    def measure(self, check, lib):
        with patch.object(p.os, "readlink", return_value="net:[2]"), \
                patch.object(p, "PLAIN", stub("print('contents')")), \
                patch.object(p, "_load", return_value=lib):
            return p.measure(SOURCE, check, original_netns="net:[1]", min_remaining_ms=30000)

    def test_no_access_on_wrong_namespace(self):
        with patch.object(p.os, "readlink", return_value="net:[1]"), \
                patch.object(p, "_cli") as start, patch.object(p, "_load") as load:
            with self.assertRaises(ValueError):
                p.measure(SOURCE, None, original_netns="net:[1]", min_remaining_ms=30000)
            start.assert_not_called()
            load.assert_not_called()

    def test_full_match_before_any_use(self):
        lib = library()
        check = Mock(return_value=True)
        result = self.measure(check, lib)
        self.assertNotIn("contents", str(result))
        self.assertEqual(result["reason"], "complete")
        self.assertEqual(check.call_count, 12)
        for call in check.call_args_list:
            self.assertEqual(call.args, (SOURCE, "contents"))
            self.assertEqual(call.kwargs, dict(min_remaining_ms=30000, version="1.0.9"))
        self.assertEqual(lib.nft_ctx_new.call_count, 6)
        self.assertEqual(lib.nft_ctx_free.call_count, 6)
        lib.nft_run_cmd_from_buffer.assert_called_with(5, b"list table ip neuroprobe269\n")
        rows = result["rows"]
        self.assertEqual([r["mode"] for r in rows], ["plain","library","library","plain"]*3)
        for r in rows:
            if r["mode"] == "plain":
                d = drain_cost(r)
                self.assertEqual(d["tail"], d["data"]+d["drain"]+d["reap"])
            else:
                times = [r[k+"_ns"] for k in ("prepared","returned","copied","listed")]
                self.assertEqual(times, sorted(times))

    def test_failed_or_partial(self):
        for name, val in (("nft_run_cmd_from_buffer",1),("nft_ctx_buffer_error",-1),
                          ("nft_ctx_get_output_buffer",None),("nft_ctx_get_error_buffer",b"err")):
            lib = library()
            getattr(lib, name).return_value = val
            result = self.measure(Mock(return_value=True), lib)
            lib.nft_ctx_free.assert_called_once_with(5)
            self.assertEqual(result["reason"], "library_error")
            self.assertEqual(len(result["rows"]), 1)
        result = self.measure(Mock(side_effect=[True, ValueError("private")]), library())
        self.assertEqual(result["reason"], "mismatch")
        self.assertNotIn("private", str(result))
        self.assertEqual(len(result["rows"]), 2)
        self.assertIs(result["rows"][-1]["matched"], False)

    def test_no_output_and_failed_exit(self):
        for script in ("pass", "print('x');raise SystemExit(1)", "print('x'*65537)"):
            with patch.object(p, "PLAIN", stub(script)):
                with self.assertRaises((ValueError,RuntimeError)):
                    p._cli()


if __name__ == "__main__":
    unittest.main()
