# SPDX-License-Identifier: MIT
"""No real network, cgroup mounts or subprocesses in these tests."""
from contextlib import ExitStack
from pathlib import Path
from statistics import median
import json
import tempfile
import unittest
from unittest.mock import patch, Mock

import render276 as r

NAMES = [f"example.slice/s{i}.service" for i in range(5)]
IDS = {name:(1 << 40)+i for i,name in enumerate(NAMES)}
SOURCE = "create table ip neuroprobe269\n" + "".join(
    f'socket cgroupv2 level 2 "{name}" counter return\n' for name in NAMES*2)
PLAIN = SOURCE.replace("create ", "").replace("counter ", "counter packets 0 bytes 1 ").strip()
NUM = r.NAME.sub(lambda m: f"socket cgroupv2 level 2 {IDS[m[2]]}", PLAIN)
EXPECTED = r._expected(SOURCE)
SNAP = (42, IDS)


class Lines(unittest.TestCase):
    def test_primary(self):
        data = json.loads(Path(__file__).with_name("lines274-relative.json").read_bytes())
        self.assertEqual(data["cleanup"], dict(exited=True, original=True, table=True, ready=True))
        self.assertEqual(data["result"]["reason"], "complete")
        rows = data["result"]["rows"]
        self.assertEqual(len(rows), 6)
        for row in rows:
            self.assertIs(row["matched"], True)
            self.assertEqual((row["unresolved"], len(row["observed_ns"])), (0,10))
            self.assertEqual(row["last_data_ns"]-row["first_data_ns"],
                             sum(row["observed_ns"])+row["other_ns"])
        marked = [sum(x["observed_ns"]) for x in rows]
        self.assertEqual(median(marked), 201061633.5)
        self.assertEqual(sum(r["listed_ns"] >= 180000000 for r in rows), 5)
        self.assertAlmostEqual(sum(marked)/sum(r["last_data_ns"]-r["first_data_ns"] for r in rows),
                               0.9974548884)


class Translate(unittest.TestCase):
    def test_exact_restore(self):
        self.assertEqual(r._translate(NUM, EXPECTED, SNAP, SNAP), PLAIN)
        changed = NUM.replace("bytes 1", "bytes 7")
        self.assertEqual(r._translate(changed, EXPECTED, SNAP, SNAP),
                         PLAIN.replace("bytes 1", "bytes 7"))

    def test_missing_reordered_foreign_missing_level(self):
        a,b,*rest = NUM.splitlines()
        for bad in (NUM.replace("level 2", "level 3",1), NUM.replace("level 2", "level 02",1),
                    NUM.replace(str(IDS[NAMES[0]]), "42",1),
                    "\n".join([a,*rest]), "\n".join([a,rest[0],b,*rest[1:]]),
                    NUM+"\n"+b, NUM.replace(b,PLAIN.splitlines()[1])):
            with self.assertRaises(ValueError):
                r._translate(bad, EXPECTED, SNAP, SNAP)

    def test_stale_alias_wrong_device(self):
        for changed in (dict(IDS,new=5), {**IDS,NAMES[1]:IDS[NAMES[0]]},
                        {**IDS,NAMES[0]:5}, {**IDS,NAMES[0]:True},
                        {**IDS,NAMES[0]:1<<64}, {}):
            with self.assertRaises(ValueError):
                r._translate(NUM,EXPECTED,SNAP,(42,changed))
            with self.assertRaises(ValueError):
                r._translate(NUM,EXPECTED,(42,changed),(42,changed))
        with self.assertRaises(ValueError):
            r._translate(NUM,EXPECTED,SNAP,(41,IDS))

    def test_replaced_directory_and_symlink(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(r,"ROOT",tmp), ExitStack() as stack:
            for name in NAMES:
                (Path(tmp)/name).mkdir(parents=True)
            before = r._snapshot(EXPECTED, stack)
            path = Path(tmp)/NAMES[0]
            moved = path.rename(path.with_name("old"))
            path.mkdir()
            after = r._snapshot(EXPECTED, stack)
            self.assertNotEqual(before, after)
            path.rmdir()
            path.symlink_to(moved)
            with self.assertRaises(OSError):
                r._snapshot(EXPECTED, stack)

    def test_no_access_on_wrong_namespace(self):
        with patch.object(r.os,"readlink",return_value="net:[1]"), patch.object(r,"_sample") as sample:
            with self.assertRaises(ValueError):
                r.measure(SOURCE,None,original_netns="net:[1]",min_remaining_ms=30000)
            sample.assert_not_called()

    def test_paired_arms_and_no_private_data(self):
        def fake(cmd, **kwargs):
            return Mock(stdout=(NUM if cmd[1]=="ids" else PLAIN).encode(),stderr=b"",returncode=0)
        check = Mock(return_value=True)
        with patch.object(r.os,"readlink",return_value="net:[2]"), \
                patch.object(r,"_snapshot",return_value=SNAP) as snap, \
                patch.object(r.subprocess,"run",side_effect=fake):
            out = r.measure(SOURCE,check,original_netns="net:[1]",min_remaining_ms=30000)
        self.assertEqual(snap.call_count,16)
        self.assertEqual(check.call_count,16)
        for call in check.call_args_list:
            self.assertEqual(call.args,(SOURCE,PLAIN))
            self.assertEqual(call.kwargs,dict(min_remaining_ms=30000,version="1.0.9"))
        self.assertEqual(tuple(x["mode"] for x in out["rows"]),r.ORDER)
        self.assertNotIn("example",str(out))
        self.assertNotIn(str(IDS[NAMES[0]]),str(out))
        for row in out["rows"]:
            self.assertEqual(row["total_ns"],sum(row[k+"_ns"] for k in ("prepare","command","decode","match")))

    def test_failed_reader_stops(self):
        with patch.object(r.os,"readlink",return_value="net:[2]"), \
                patch.object(r.subprocess,"run",return_value=Mock(returncode=1)) as run:
            out = r.measure(SOURCE,None,original_netns="net:[1]",min_remaining_ms=30000)
        self.assertEqual(run.call_count,1)
        self.assertEqual(out,dict(reason="read_failed",failed_mode="plain",rows=[]))
