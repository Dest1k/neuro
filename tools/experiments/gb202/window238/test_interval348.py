# SPDX-License-Identifier: MIT
"""Replay only local evidence readers. No site or peer operations."""
from copy import deepcopy
import os
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
from tools.experiments.gb202.window238 import interval348, session
from tools.experiments.gb202.window238.test_interval304 import configuration, digest, read
from tools.experiments.gb202.window238.test_interval312 import definitions


class Guard(unittest.TestCase):
    def test_no_default(self):
        with self.assertRaises(ValueError):
            interval348.adapt("unrelated")
        for name in ("b64", "a53", "a55"):
            with self.assertRaises(ValueError):
                interval348._interval_source348(Path(name), {})


INPUTS = ("KIT342", "A54", "OPERATOR")


@unittest.skipUnless(all("WINDOW238_"+name in os.environ for name in INPUTS), "private evidence")
class Archive(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        kit, last, operator = (Path(os.environ["WINDOW238_"+name]) for name in INPUTS)
        source = (kit / "A/session81.py").read_text()
        updated = interval348.adapt(source)
        op = operator.read_text()
        session._pin(op, session.OPERATOR_SHA256)
        binding = read(last / "binding.json")
        if digest(last / "release.sha256") != binding["version"]:
            raise ValueError("unverified release")

        def confirm(manifest):
            for line in manifest.read_text().splitlines():
                pin, name = line.split("  ")
                path = manifest.parent / name
                root = manifest.parent / manifest.stem
                if manifest.stem == "release" and name == "controller.py":
                    root = manifest.parent
                if path.resolve().parent != root or digest(path) != pin:
                    raise ValueError("unexpected archive content")

        def release(folder):
            if folder != last:
                raise ValueError("unexpected origin")
            return binding, None, SimpleNamespace(cfg=configuration(last)), None

        confirm(last / "release.sha256")
        env = dict(sha=digest, get=read, p=last.parent, confirm=confirm,
                   msgHash=binding["authority"], event=binding["event"],
                   ledger=last.parents[3] / "ledger.jsonl", load_release=release, new_open=lambda: last)
        exec(definitions(op, {"fresh_cfg"}), env)
        exec(definitions(updated, {"cfg_new", "recovered81", "_pair_read", "_interval_source348",
                                   "_prior281", "_expiry281", "_calendar281", "_remaining281"}), env)
        cls.cfg = env["cfg_new"](last)
        cls.last, cls.env = last, env
        cls.source, cls.updated = source, updated

    def test_thermal_stop_before_cut(self):
        last = self.last
        evidence = read(last / "prelaunch-evidence.json")
        archived = last / "preserved"
        fault = read(archived / "aborted.json")
        self.assertEqual(fault["reason"], evidence["error"])
        first = fault["reason"][2]["first"]
        self.assertEqual(tuple(first[k] for k in ("phase", "code", "gpu", "temp_c", "samples", "thermal_flags")),
                         ("stock", "thermal", 0, 91, 0, 0))
        self.assertLess(first["wall_ns"], first["limit_ns"])
        timestamps = evidence["boottime_ns"]
        for name in ("armed", "verifier-ready", "guard-ready"):
            self.assertLess(timestamps[name], fault["t"][1])
        for name in ("intent", "guard-checked", "closed-bound", "notice", "baseline"):
            self.assertNotIn(name, timestamps)
            self.assertFalse((archived / (name+".json")).exists())
        for name in ("guard-result", "guard-post"):
            observed = read(archived / (name+".json"))
            self.assertEqual(observed["outcome"], "observed")
            self.assertIsNone(observed["effect"]["gate"]["interval"])
        ret = read(last / "retire/verify.json")["data"]
        self.assertTrue(all(ret[k] for k in ("services", "stable", "no_pending_action", "independent")))
        self.assertTrue(ret["final"]["open"])
        self.assertEqual((ret["final"]["refused"], ret["final"]["unknown"]), (34, 3))

    def test_probe_bounds_and_launch(self):
        last = self.last
        folder = last.parent / "pair342"
        self.assertEqual(digest(folder / "SHA256SUMS"),
                         "fcb441ab5f30220e6466a41bad92ebe88264ee2064974613ef8f7e9e2b6fb3d8")
        for line in (folder / "SHA256SUMS").read_text().splitlines():
            pin, name = line.split("  ")
            self.assertEqual(digest(folder / name), pin)
        probe = read(folder / "a-released.json")["data"]
        entry = read(folder / "a54-entry308.json")
        self.assertTrue(probe["ok"] and probe["last"]["open"])
        self.assertEqual(probe["series"], [87, 87, 87, 88])
        fault = read(last / "preserved/aborted.json")["t"][1]
        self.assertEqual(fault - probe["last"]["at"], 25_643_838_917)
        self.assertEqual(fault - probe["first"]["at"], 29_588_655_249)
        self.assertEqual(fault - read(last / "issue/calendar.json")["data"]["end"], 14_749_234_551)
        self.assertEqual(entry["sizes"], [40136, 12134])
        self.assertEqual(entry["launch_reply_age_ns"], 2_501_562_362)
        self.assertLess(entry["launch_reply_age_ns"], entry["limit_ns"])
        self.assertEqual(entry["limit_ns"], 6_000_000_000)
        self.assertEqual(len(entry["clock306"]), 6)

    def test_no_invented_window_or_reused_clock(self):
        cfg = deepcopy(self.cfg)
        env, last = self.env, self.last
        self.assertEqual(self.updated.split("def _open281(")[1], self.source.split("def _open281(")[1])
        self.assertNotIn("no_window", read(last / "closed.json"))
        self.assertEqual(env["_prior281"](last, cfg),
                         read(last.parent / "b64/preserved/baseline.json")["row"]["interval"][1])
        self.assertEqual(cfg, self.cfg)
        verified = read(last / "retire/verify.json")["data"]
        self.assertEqual(cfg["last_seen"]["at"], verified["final"]["at"])
        self.assertEqual(cfg["floor"]["at"], verified["before"]["at"])
        now = cfg["last_seen"]["at"] + 1
        future = dict(boot=cfg["boot"], instance=cfg["instance"], begin=now, end=now+1)
        env["_calendar281"](last, cfg, future)
        for sample in (read(last / "issue/calendar.json")["data"], future | dict(boot="stale"),
                       future | dict(instance="wrong"), future | dict(end=now)):
            with self.assertRaises(ValueError):
                env["_calendar281"](last, cfg, sample)
        for bad in (configuration(last), cfg | dict(APPGEN="wrong"), cfg | dict(PROXY=-1)):
            with self.assertRaises(ValueError):
                env["_prior281"](last, bad)

    def test_contradictory_evidence(self):
        last = self.last
        for path, key, value in (("prelaunch-evidence.json", "no_window", False),
                                 ("prelaunch-evidence.json", "delivery_unknown", True),
                                 ("prelaunch-evidence.json", "previous_expiry", 1),
                                 ("prelaunch-evidence.json", "previous_interval", "A54"),
                                 ("retire/slot.closed.json", "remaining", 1),
                                 ("retire/verify.json", "data", read(last/"retire/verify.json")["data"] | {"independent": False}),
                                 ("../b64/worker-closed.json", "worker_restored", False)):
            def changed(p):
                return read(p) | {key: value} if p.resolve() == (last / path).resolve() else read(p)
            with self.subTest(path=path, key=key), patch.dict(self.env, get=changed):
                with self.assertRaises((ValueError, AssertionError)):
                    self.env["_prior281"](last, self.cfg)

    def test_broken_bindings(self):
        for name in ("closed.json", "issued.json", "binding.json", "prelaunch-evidence.json",
                     "retire/slot.closed.json", "retire/verify.json", "../b64/worker-closed.json",
                     "../b64/closed.json", "../b64/worker-retire/returned.json", "../b64/retire/verify.json",
                     "../b64/preserved/baseline.json"):
            broken = (self.last / name).resolve()
            with self.subTest(path=name), patch.dict(self.env, sha=lambda p: "0"*64 if p.resolve() == broken else digest(p)):
                with self.assertRaises((ValueError, AssertionError)):
                    self.env["_prior281"](self.last, self.cfg)


if __name__ == "__main__":
    unittest.main()
