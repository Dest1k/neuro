# SPDX-License-Identifier: MIT
"""In-process fixtures only. No controller, workload, transport or systemd."""
import ctypes
import os
from pathlib import Path
import re
import runpy
import select
import struct
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch


class Recovery(unittest.TestCase):
    def setUp(self):
        startup = dict(stock=1, birth=3, miner=4, runtime=2)
        original = dict(pid=4, generation="baseline", revision=7, admitted=5, unknown=1,
                        at=20, interval=[1, 200])
        replacement = dict(pid=6, generation="fresh",revision=1,admitted=0,unknown=0,
                           at=30,interval=[1, 200])
        self.rows = [replacement,dict(replacement,at=31)]
        self.events = {"startup":startup}

        def eq(_name, a, b, ok=None):
            self.assertTrue(a == b if ok is None else ok)

        def record(name, **kwargs):
            self.assertNotIn(name,self.events)
            self.events[name]=kwargs

        self.ns = dict(proof19=lambda _:original, readrec=self.events.__getitem__,
                       rec=record, have=self.events.__contains__, eq19=eq,
                       observed19=lambda closed:self.rows.pop(0), progress19=Mock(),
                       ORIGINAL_GENERATION19="baseline", stock19=lambda:(1,3),
                       owner53=Mock(), guard_data=lambda:1, expected={"protection":1},
                       status19=lambda s:s, ac=SimpleNamespace(status=lambda:(2,4,False,0,0)),
                       demand=lambda:0,clear26=lambda x:self.assertEqual(x,0),
                       tag="test",shield="guard",nft="fixture",present53=lambda _:True,
                       text=lambda *_:"reject with tcp reset "*4+"expires "*3+" @local4 @engine",
                       load53=Mock(), owned_marker19=Mock(), no_slot19=Mock())
        exec(runpy.run_path(str(Path(__file__).with_name("restore.py")))["_READY"],self.ns)

    def test_return(self):
        self.ns["restored241"]()
        self.assertEqual(self.events["back"]["at"],31)
        self.ns["owner53"].assert_called_once_with(True)

    def test_still_original(self):
        earlier=self.ns["proof19"](None)
        self.rows[:]=[dict(earlier,at=i) for i in (38,39)]
        self.ns["restored241"]()
        self.ns["owner53"].assert_called_once_with(False)

    def test_no_proof_on_unconfirmed_recovery(self):
        for key,bad in (("guard_data",lambda:0),("stock19",lambda:(2,1)),
                        ("demand", lambda:1),("text",lambda *_:""),("present53",lambda _:False),
                        ("ac",SimpleNamespace(status=lambda:(2,4,True,0,0)))):
            self.setUp()
            self.ns[key]=bad
            with self.subTest(field=key),self.assertRaises(AssertionError):
                self.ns["restored241"]()
            self.assertNotIn("back",self.events)
        for key in ("generation","pid","interval","unknown","revision","at","admitted"):
            self.setUp()
            self.rows[1][key]=0 if key!="generation" else "other"
            if key in ("unknown","admitted"):
                self.rows[1][key]=1
            with self.subTest(field=key),self.assertRaises(AssertionError):
                self.ns["restored241"]()
            self.assertNotIn("back",self.events)


@unittest.skipUnless(sys.platform=="linux" and hasattr(time,"CLOCK_BOOTTIME"),"Linux BOOTTIME")
class KernelClock(unittest.TestCase):
    def test_real_clock_and_early_release(self):
        for early in (False,True):
            with tempfile.TemporaryDirectory() as tmp:
                folder = Path(tmp)
                now = lambda: time.clock_gettime_ns(time.CLOCK_BOOTTIME)
                seen = []
                due = now() + (10**9 if early else 100_000_000)

                def record(name,**row):
                    self.assertEqual(name,"watch-ready")
                    self.assertEqual(row["due"],due)
                    seen.append(row["pid"])
                    if early:
                        (folder/"released").touch()

                ns=dict(P=Path, os=os, re=re, time=time, select=select, struct=struct,
                        ctypes=ctypes, integrity=lambda:None, bt=now, base=folder,
                        rec=record,have=lambda key:(folder/key).exists())
                exec(runpy.run_path(str(Path(__file__).with_name("clock241.py")))["_CLOCK"],ns)
                ns["due241"]=lambda:due
                with patch.dict(os.environ,{"INVOCATION_ID":"0"*32}):
                    ns["rescue58"]()
                self.assertEqual(seen,[os.getpid()])
                self.assertEqual(now()<due,early)


if __name__=="__main__":
    unittest.main()
