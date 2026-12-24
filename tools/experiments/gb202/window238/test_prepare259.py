# SPDX-License-Identifier: MIT
"""Compile W32 text and isolate prepare with only synthetic paths and builders."""
import ast
from copy import deepcopy
from hashlib import sha256
import os
from pathlib import Path, PurePosixPath
import re
import sys
from types import SimpleNamespace
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
from tools.experiments.gb202.window238 import pair249, prepare259, session


ROOTS = {k: os.getenv("WINDOW238_" + k) for k in ("SESSION", "OPERATOR", "RETIRE")}
PINS = dict(builder_sha="a"*64, origin_sha="b"*64)
IDS = ["GPU-" + str(i)*36 for i in range(4)]
CHECKS = "c"*64
JOB = f"CHECKS26='{CHECKS}'\n".encode()
FILES = {"release/job.py": JOB, "release/client.py": b"client"}


class PathStub(PurePosixPath):
    def mkdir(self, **kw):
        pass

    def read_bytes(self):
        if self.name == "ledger":
            return b"closed.json\nworker-closed.json\n"
        if self.name in ("closed.json", "worker-closed.json"):
            return self.name.encode() + b"\n"
        return FILES["release/" + self.name]

    def exists(self):
        assert self == PathStub("b50/success-evidence.json")
        return False


def node(text):
    item, = (n for n in ast.parse(text).body if getattr(n, "name", "") == "prepare")
    return item


class Harness:
    def __init__(self, leg, *, continuation=False, after_b50=False):
        self.leg = leg
        self.after_b50 = after_b50
        self.last = PathStub("g03" if leg == "B" else "b49")
        self.name = "b49" if leg == "B" else "a43"
        self.ref = None if leg == "B" else "b49"
        self.calls, self.written = [], {}
        self.hashes = {"kit/build81.py": PINS["builder_sha"], "clear247/state.json": PINS["origin_sha"]}
        self.origin = dict(stock=23, birth=90, miner=17, runtime=8, gateway_birth=43,
                           protection={}, boot="guest", instance="machine", profile="config", file=[1, 2],
                           APPGEN="new", PROXY=54, app_hash="new-body", wire=[], template=[],
                           floor={"at": 10}, last_seen={"at": 10})
        self.previous = dict(deepcopy(self.origin), physical_uuids=IDS, uuid=IDS[0],
                             worker_generation="4"*32, generation252="4"*32)
        state = dict(self.origin, cfg={k: self.origin[k] for k in ("PROXY", "APPGEN", "app_hash")},
                     operation="gateway", authority="control", ledger="ledger")
        clean = dict(clean=True, committed=True, health=[200, 200, 401], protection=True,
                     returned=dict(digest="new-body"), rows=dict(committed=dict(generation="new", pid=54)))
        final = dict(at=42)
        self.records = {
            "clear247/state.json": state,
            "g03/issued.json": dict(control="control"),
            "g03/closed.json": dict(leg="G", committed=True, service_verified=True,
                                    slot_released=True, spent=True, grant=False, operation="gateway",
                                    proof="g03/issue/confirmed.json", installed="new-body"),
            "g03/issue/confirmed.json": dict(committed=True, restored=True, clean=True),
            "g03/issue/clean.json": dict(data=clean),
            "g03/retire/slot.closed.json": dict(return_check="g03/issue/clean.json"),
            "runtime.json": dict(data=dict(uuid=IDS[0])),
            "resume1-read.json": dict(data=dict(uuid=IDS[0])),
            "b49/retire/slot.closed.json": dict(intent="b49/retire/slot.intent.json"),
            "b49/retire/slot.intent.json": dict(return_check="b49/retire/verify.json"),
            "b49/retire/verify.json": dict(data=dict(http=[200, 200, 401], ok=True,
                                                    missing=True, protections=True, released=True, final=final)),
            "b49/closed.json": dict(final_gateway=deepcopy(final)),
            "b49/preserved/restored.json": dict(stock=55),
        }
        self.certificate = dict(leg="B", generation="4"*32, operation="work", checks=CHECKS)
        self.prior = dict(config_origin=PINS["origin_sha"], operation="work")
        self.generation = "7"*32
        if continuation or after_b50:
            self.last = PathStub("b49" if leg == "B" else "b50")
            self.name = "b50" if leg == "B" else "a43"
            self.ref = None if leg == "B" else "b50"
            self.records.update({k.replace("b49/", "b50/"): deepcopy(v)
                                 for k, v in self.records.items() if k.startswith("b49/")})
            self.records["b50/retire/slot.closed.json"]["intent"] = "b50/retire/slot.intent.json"
            self.records["b50/retire/slot.intent.json"]["return_check"] = "b50/retire/verify.json"
            self.records["b49/closed.json"] = dict(leg="B", no_window=True)
            self.records["b49/binding.json"] = dict(generation="2"*32)
            self.hashes["b49/retire/verify.json"] = PINS["origin_sha"]
            self.origin.update(last_seen=dict(at=20, pid=54, generation="new", interval=None),
                               reconciled=(54, "new", 10, 0), miner=18)
            self.previous.update(deepcopy(self.origin))
            self.fresh = deepcopy(self.origin)
        if after_b50:
            self.last = PathStub("b50" if leg == "B" else "b51")
            self.name = "b51" if leg == "B" else "a43"
            self.ref = None if leg == "B" else "b51"
            self.records.update({k.replace("b50/", "b51/"): deepcopy(v)
                                 for k, v in self.records.items() if k.startswith("b50/")})
            self.records["b51/retire/slot.closed.json"]["intent"] = "b51/retire/slot.intent.json"
            self.records["b51/retire/slot.intent.json"]["return_check"] = "b51/retire/verify.json"
            self.hashes["b50/retire/verify.json"] = PINS["origin_sha"]
            self.records["b50/retire/slot.intent.json"]["return_check"] = PINS["origin_sha"]
            self.records["b50/retire/verify.json"]["data"].update(independent=True, final=dict(at=42, open=True))
            bind = dict(event="event", authority="assignment", operation="failed", generation="3"*32,
                        version="prior", leg="B", pair_ref=None, pair_proof=None)
            outcome = dict(hardware_trial=True, delivery=2, model_requests=2, comparison_eligible=False)
            self.records.update({
                "b50/binding.json": bind,
                "b50/issued.json": dict(binding="b50/binding.json"),
                "b50/closed.json": dict(**outcome, operation="failed", version="prior", leg="B",
                                        spent=True, slot_released=True, service_verified=True,
                                        proof="b50/prelaunch-evidence.json", retirement="b50/retire/slot.closed.json",
                                        final_gateway=dict(at=42, open=True)),
                "b50/prelaunch-evidence.json": dict(**bind, **outcome, success=False, return_ok=True,
                                                     delivery_unknown=False, confirmed_exits=2,
                                                     observed="b50/issue/observe.json", inventory="b50/preserved.sha256"),
                "b50/worker-closed.json": dict(previous="b50/closed.json", operation="failed", worker_restored=True,
                                               service_verified=True, remaining=0, proof="b50/worker-retire/returned.json"),
                "b50/worker-retire/returned.json": dict(ok=True, receipt="b50/worker-retire/dispose.json",
                                                       verified=dict(missing=True, independent=True,
                                                                     released=True, total=1234)),
            })
            self.origin.update(stock=55, birth=120, miner=19, floor=dict(at=40),
                               last_seen=dict(at=42, pid=54, generation="new", interval=None),
                               reconciled=(54, "new", 40, 0))
            self.previous.update(deepcopy(self.origin))
            self.fresh = deepcopy(self.origin)

    def build(self, leg, generation, ids, previous, verified, restored, folder, recovered):
        self.calls.append("build")
        assert leg == self.leg and generation == "7"*32 and ids == IDS
        assert folder == self.last and recovered == "recovery"
        cfg = dict(deepcopy(self.origin), generation252=generation, physical_uuids=ids)
        if leg == "B":
            assert previous is verified is restored is None
            cfg.update(uuid=ids[0], worker_generation=generation)
        else:
            assert previous is self.previous
            assert verified is self.records[self.ref + "/retire/verify.json"]["data"]
            assert restored is self.records[self.ref + "/preserved/restored.json"]
            cfg["floor"] = verified["final"]
        ctl = dict(bound=lambda c: c["floor"],
                   Bundle=lambda *args: SimpleNamespace(cfg=cfg, origin={}, code=lambda *a, **k: "stage"),
                   checked_stage=lambda *args: self.calls.append("stage"))
        return cfg, FILES, ctl

    def execute(self, text):
        def loader(path):
            if path == self.last:
                return self.prior, None, SimpleNamespace(cfg=self.previous), None
            return [self.written[str(path / "binding.json")]]

        def ids(origin):
            assert origin is self.origin
            return IDS

        def ref(name, side):
            assert side == "A" and name == self.ref
            self.calls.append("reference")
            return self.certificate

        def cfg_new(last):
            assert last == PathStub("b50" if self.after_b50 else "b49")
            self.calls.append("cfg_new")
            return self.fresh

        ns = dict(p=PathStub(), v81=PathStub("kit"), ledger=PathStub("ledger"), op="operator",
                  get=lambda path: self.records[str(path)], sha=lambda f: self.hashes.get(str(f), str(f)),
                  new_open=lambda: self.last, re=re, _pair_reference=ref, physical_uuids=ids,
                  cfg_new=cfg_new, load_release=loader, recovered81="recovery",
                  secrets=SimpleNamespace(token_hex=lambda n: self.generation),
                  runpy=SimpleNamespace(run_path=lambda path: dict(prepare259=self.build, ORIGIN259=self.origin)),
                  idle_tests=lambda src: self.calls.append("idle"), kit_pin=lambda files: (b"manifest", "version"),
                  msgHash="assignment", event="event", write=lambda *a: None, confirm=lambda f: None,
                  save=lambda f, v: self.written.update({str(f): v}), now=lambda: 1,
                  dig=lambda raw: sha256(raw).hexdigest(), print=lambda *a, **k: None)
        funcs = [n for n in ast.parse(text).body if isinstance(n, ast.FunctionDef)
                 and n.name in ("_pair_read", "prepare")]
        exec(compile(ast.Module(funcs, []), "<prepare stub>", "exec", optimize=0), ns)
        ns["prepare"](self.name, self.leg, self.ref)


class Inputs(unittest.TestCase):
    def test_bad_arguments(self):
        for key, value in (("leg", "AB"), ("builder_sha", None), ("origin_sha", "x"*64),
                           ("continuation", 1), ("after_b50", 1)):
            with self.assertRaises(ValueError):
                prepare259.adapt("", **(dict(PINS, leg="B") | {key: value}))


@unittest.skipUnless(all(ROOTS.values()), "provide W32 operator, session and retirement sources")
class Pinned(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        def read(k):
            return Path(ROOTS[k]).read_text()
        cls.base = {leg: session.adapt(read("SESSION"), read("OPERATOR"), pair249.schedule(leg),
                                       retire=read("RETIRE")) for leg in ("A", "B")}
        cls.text = {k: prepare259.adapt(v, k, **PINS) for k, v in cls.base.items()}
        cls.resumed = {k: prepare259.adapt(v, k, **PINS, continuation=True) for k, v in cls.base.items()}
        cls.recovered = {k: prepare259.adapt(v, k, **PINS, after_b50=True) for k, v in cls.base.items()}

    def test_only_prepare_changes(self):
        for leg, original in self.base.items():
            text = self.text[leg]
            mask = lambda s: s.replace(ast.get_source_segment(s, node(s)), "<prepare>")
            self.assertTrue(mask(text) == mask(original))
            for bad in (text, original.replace("tests=idle_tests", "tests=wrong"),
                        self.base["B" if leg == "A" else "A"]):
                with self.assertRaises(ValueError):
                    prepare259.adapt(bad, leg, **PINS)

    def test_b_then_a_with_synthetic_data(self):
        for leg in ("B", "A"):
            h = Harness(leg)
            before = deepcopy(h.previous)
            h.execute(self.text[leg])
            self.assertEqual(h.previous, before)
            bind = h.written[h.name + "/binding.json"]
            self.assertEqual(bind["generation"], "7"*32)
            self.assertEqual(bind["pair_ref"], h.ref)
            self.assertEqual(bind["ranks"], [0, 1, 2, 3] if leg == "B" else [])
            self.assertTrue(h.written[h.name + "/prepared.json"]["preparation_only"])
            if leg == "B":
                self.assertEqual(h.calls, ["build", "idle", "stage"])
                self.assertEqual(bind["config_origin"], PINS["origin_sha"])
                self.assertIsNone(bind["pair_proof"])
            else:
                self.assertEqual(h.calls, ["reference", "build", "idle", "stage"])
                self.assertEqual(bind["config_origin"], "b49/retire/verify.json")
                self.assertEqual(h.written["a43/B.json"], h.certificate)
                self.assertEqual(h.written["a43/link.json"]["proof"], "b49/success-evidence.json")

    def test_no_build_on_mismatched_return(self):
        for leg, key in (("B", "clear247/state.json"), ("B", "g03/issue/confirmed.json"),
                         ("B", "g03/issue/clean.json"), ("B", "ledger"),
                         ("A", "b49/retire/verify.json"), ("A", "b49/retire/slot.intent.json"),
                         ("A", "kit/build81.py"), ("B", "kit/build81.py")):
            h = Harness(leg)
            h.hashes[key] = "changed"
            with self.subTest(key=key), self.assertRaises(AssertionError):
                h.execute(self.text[leg])
            self.assertNotIn("build", h.calls)
            self.assertFalse(h.written)

    def test_pair261_synthetic(self):
        for leg in ("B", "A"):
            h = Harness(leg, continuation=True)
            h.execute(self.resumed[leg])
            bind = h.written[h.name + "/binding.json"]
            self.assertEqual(bind["generation"], h.generation)
            self.assertEqual(bind["pair_ref"], h.ref)
            if leg == "B":
                self.assertEqual(h.calls, ["cfg_new", "build", "idle", "stage"])
                self.assertEqual(bind["config_origin"], PINS["origin_sha"])
            else:
                self.assertEqual(h.calls, ["reference", "build", "idle", "stage"])
                self.assertEqual(bind["config_origin"], "b50/retire/verify.json")
                self.assertEqual(h.written["a43/link.json"]["proof"], "b50/success-evidence.json")

    def test_pair261_must_bind_the_verified_return(self):
        for change in (
            lambda h: h.hashes.update({"b49/retire/verify.json": "changed"}),
            lambda h: h.records["b49/closed.json"].update(no_window=False),
            lambda h: h.records["b49/closed.json"].update(leg="A"),
            lambda h: h.fresh.update(last_seen=h.fresh["floor"]),
            lambda h: h.fresh.update(miner=17),
            lambda h: h.origin.update(generation252="2"*32),
            lambda h: h.origin.update(physical_uuids=IDS),
        ):
            h = Harness("B", continuation=True)
            change(h)
            with self.assertRaises(AssertionError):
                h.execute(self.resumed["B"])
            self.assertNotIn("build", h.calls)
            self.assertFalse(h.written)

    def test_pair261_rejects_reuse(self):
        for leg, changes in (("B", dict(last=PathStub("g03"))), ("B", dict(ref="b49")),
                             ("B", dict(name="b49")), ("B", dict(generation="2"*32)),
                             ("A", dict(generation="2"*32)), ("A", dict(generation="4"*32)),
                             ("A", dict(last=PathStub("b49"), ref="b49"))):
            h = Harness(leg, continuation=True)
            vars(h).update(changes)
            with self.subTest(leg=leg, changes=changes), self.assertRaises(AssertionError):
                h.execute(self.resumed[leg])
            self.assertNotIn("build", h.calls)
            self.assertFalse(h.written)

    def test_pair266_binds_aborted_window_and_only_pairs_with_new_success(self):
        for leg in ("B", "A"):
            h = Harness(leg, after_b50=True)
            h.execute(self.recovered[leg])
            bind = h.written[h.name + "/binding.json"]
            self.assertEqual(bind["generation"], h.generation)
            if leg == "B":
                self.assertEqual(h.calls, ["cfg_new", "build", "idle", "stage"])
                self.assertEqual(bind["config_origin"], PINS["origin_sha"])
                self.assertIsNone(bind["pair_ref"])
                self.assertIsNone(bind["pair_proof"])
            else:
                self.assertEqual(h.calls, ["reference", "build", "idle", "stage"])
                self.assertEqual(bind["config_origin"], "b51/retire/verify.json")
                self.assertEqual(h.written["a43/link.json"], dict(reference="b51", proof="b51/success-evidence.json"))

    def test_pair266_refuses_incomplete_or_mismatched_recovery(self):
        for key, fields in (
            ("closed", dict(no_window=True)), ("closed", dict(service_verified=False)),
            ("closed", dict(version="changed")), ("closed", dict(final_gateway={})),
            ("prelaunch-evidence", dict(success=True)), ("prelaunch-evidence", dict(delivery_unknown=True)),
            ("prelaunch-evidence", dict(confirmed_exits=1)), ("prelaunch-evidence", dict(return_ok=False)),
            ("retire/slot.intent", dict(return_check="other")), ("worker-closed", dict(remaining=1)),
            ("worker-closed", dict(operation="other")), ("worker-retire/returned", dict(ok=False)),
        ):
            h = Harness("B", after_b50=True)
            h.records["b50/" + key + ".json"].update(fields)
            with self.subTest(key=key, fields=fields), self.assertRaises(AssertionError):
                h.execute(self.recovered["B"])
            self.assertNotIn("build", h.calls)
            self.assertFalse(h.written)
        for change in (
            lambda h: h.hashes.update({"b50/retire/verify.json": "other"}),
            lambda h: h.hashes.update({"b50/worker-retire/dispose.json": "other"}),
            lambda h: h.records["b50/worker-retire/returned.json"]["verified"].update(independent=False),
            lambda h: h.records["b50/retire/verify.json"]["data"].update(independent=False),
            lambda h: h.fresh.update(stock=23), lambda h: h.fresh.update(miner=18),
        ):
            h = Harness("B", after_b50=True)
            change(h)
            with self.assertRaises(AssertionError):
                h.execute(self.recovered["B"])
            self.assertNotIn("build", h.calls)
            self.assertFalse(h.written)

    def test_pair266_rejects_wrong_predecessor_and_reused_generation(self):
        for leg in ("A", "B"):
            with self.assertRaises(ValueError):
                prepare259.adapt(self.base[leg], leg, **PINS, continuation=True, after_b50=True)
            changes = [dict(generation=g*32) for g in ("234" if leg == "A" else "23")]
            changes.append(dict(ref="b50", last=PathStub("b50")) if leg == "A" else dict(last=PathStub("b49")))
            for change in changes:
                h = Harness(leg, after_b50=True)
                vars(h).update(change)
                with self.subTest(leg=leg, change=change), self.assertRaises(AssertionError):
                    h.execute(self.recovered[leg])
                self.assertNotIn("build", h.calls)
                self.assertFalse(h.written)

    def test_wrong_predecessor_or_side(self):
        for leg in ("A", "B"):
            for field, value in (("last", PathStub("g01")), ("ref", "b48")):
                h = Harness(leg)
                setattr(h, field, value)
                with self.assertRaises(AssertionError):
                    h.execute(self.text[leg])
                self.assertNotIn("build", h.calls)
            h = Harness(leg)
            with self.assertRaises(ValueError):
                h.execute(self.text["B" if leg == "A" else "A"])
            self.assertFalse(h.calls)
