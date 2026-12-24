# SPDX-License-Identifier: MIT
"""Offline A43 evidence and text assembly tests. No session execution."""
import ast
from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
from tools.experiments.gb202.window238 import origin281 as origin, prepare259, session


def sample():
    before = dict(at=9, revision=3, pid=4, generation="g", admitted=11, completed=10,
                  unknown=1, active=0, pending=0, refused=0, interval=[1, 200])
    after = dict(before, at=130, refused=2, interval=None, revision=4)
    opened = dict(after, at=140, admitted=13, completed=12)
    final = dict(opened, open=True, at=160)
    health = [200, 200, 401]
    close = dict(leg="A", delivery_unknown=True, model_requests=None, delivery=None,
                 confirmed_exits=0, hardware_trial=False, comparison_eligible=False,
                 spent=True, service_verified=True, slot_released=True, grant=False, final_gateway=final)
    aborted = dict(close, mode="parallel", success=False, aborted_no_request=False, pair_ref="b52",
                   worker_created=False, return_ok=True, observer_failed=False, gateway=opened,
                   clients=[dict(status="fault", before_body=False, confirmed=False) for _ in range(2)])
    recovery = dict(independent=True, ok=True, released=True, missing=True, protections=True,
                    final=deepcopy(final), http=health)
    records = dict(baseline=dict(kraken=False, row=before), spent=dict(clients=[dict(rid=r) for r in "xy"]),
                   restored=dict(before=after, gate=deepcopy(opened), stock_contexts=4, http=list(health)))
    for i, rid in enumerate("xy", 1):
        records[f"client-{i}-fault"] = dict(rid=rid, report=dict(
            start_ns=10+i, headers_sent_ns=15+i, finish_ns=20+i, error="line_too_large",
            chunk_ns=[], request_id_mode="json_sse", ok=False, error_free=False))
    for k in ("guard-result", "guard-post"):
        records[k] = dict(outcome="observed", verifier_lost=False)
    return aborted, close, recovery, records


class Boundary(unittest.TestCase):
    def test_exact_without_reclassifying(self):
        items = sample()
        old = deepcopy(items)
        self.assertIsNone(origin._prebody281(*items))
        self.assertEqual(items, old)

    def test_reject_any_later_progress(self):
        for i in (1, 2):
            for key, value in (("interim_ns", None), ("body_ns", 21), ("sent_ns", 22),
                               ("error", "timeout"), ("chunk_ns", [1]), ("finish_ns", 131),
                               ("headers_sent_ns", True), ("start_ns", 15+i)):
                *proof, records = sample()
                records[f"client-{i}-fault"]["report"][key] = value
                with self.subTest(i=i, key=key), self.assertRaises(ValueError):
                    origin._prebody281(*proof, records)
            for key in (f"before-body-{i}", f"client-{i}-unknown", f"client-{i}-exited"):
                *proof, records = sample()
                records[key] = {}
                with self.assertRaises(ValueError):
                    origin._prebody281(*proof, records)
        *proof, records = sample()
        records["client-1-fault"]["rid"] = "y"
        with self.assertRaises(ValueError):
            origin._prebody281(*proof, records)

    def test_gateway_drift_and_extra_traffic(self):
        for change in (dict(generation="other"), dict(pid=5), dict(revision=5), dict(active=1),
                       dict(admitted=12, completed=11), dict(unknown=2, completed=9),
                       dict(pending=1), dict(refused=1), dict(refused=3), dict(interval=[2, 200])):
            *proof, records = sample()
            records["restored"]["before"].update(change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                origin._prebody281(*proof, records)

    def test_preserve_negative_and_independent_recovery(self):
        for i in (0, 1):
            for key, value in (("confirmed_exits", 1), ("confirmed_exits", False), ("model_requests", 0),
                               ("delivery", 0), ("delivery_unknown", False), ("comparison_eligible", True)):
                items = sample()
                items[i][key] = value
                with self.assertRaises(ValueError):
                    origin._prebody281(*items)
        for i, key in ((0, "return_ok"), (1, "spent"), (1, "slot_released"), (1, "service_verified"),
                       (2, "independent"), (2, "protections"), (2, "released"), (2, "missing")):
            items = sample()
            items[i][key] = False
            with self.assertRaises(ValueError):
                origin._prebody281(*items)
        *proof, records = sample()
        records["guard-post"]["verifier_lost"] = True
        with self.assertRaises(ValueError):
            origin._prebody281(*proof, records)

    def test_bad_inputs(self):
        for text, leg in (("", "A"), ("", "b"), ([], "B"), ("", [])):
            with self.assertRaises(ValueError):
                origin.adapt(text, leg)


@unittest.skipUnless(os.getenv("WINDOW238_PAIR278"), "requires sealed PAIR278 files")
class Sessions(unittest.TestCase):
    def test_paired_anchors(self):
        for leg in "BA":
            saved = (Path(os.environ["WINDOW238_PAIR278"]) / leg / "session81.py").read_text()
            old = "9a4a07555d2cee8d0dd65631e5f622294e9dd7dde7354e3df04c582f438c69ce"
            original = session._once(saved, old, origin.ORIGIN)
            text = session._once(original, "astra-scale26-pair278/", "new-fixture/")
            result = origin.adapt(text, leg)
            funcs = {node.name: node for node in ast.parse(result).body if isinstance(node, ast.FunctionDef)}
            args = ("b53", "B", None) if leg == "B" else ("a44", "A", "b53")
            self.assertEqual(ast.literal_eval(funcs["prepare"].body[0].test.comparators[0]), args)
            self.assertEqual(ast.literal_eval(funcs["run"].body[0].test.comparators[0]), args[0])
            self.assertEqual(result.split("def new_open()")[0], text.split("def new_open()")[0])
            for name in ("b49", "b50", "b51", "b52", "a43"):
                guard = f"assert generation!=get(p/'{name}/binding.json')['generation']"
                self.assertLess(result.index(guard), result.index("ns['prepare259']"))
            self.assertIn("assert previous is None or generation!=previous['generation252']", result)
            if leg == "B":
                self.assertIn("def deliver(name):\n assert name=='b53'", result)
                self.assertIn("assert last==p/'a43' and ref is None and name=='b53'", result)
                self.assertIn("_pair_link(last,binding,p/'b52')", result)
                self.assertIn("first=_pair_reference(ref,bind['leg'])", result)
                self.assertIn("assert end['worker_restored'] and end['service_verified']", result)
                self.assertLess(result.index("_prebody281(aborted,close,recovery,records281)"),
                                result.index("fresh=cfg_new(last)"))
                self.assertIn("assert origin==fresh", result)
            else:
                self.assertIn(" assert ref=='b53' and name=='a44'\n" + prepare259._A, result)
                self.assertIsInstance(funcs["deliver"].body[0], ast.Raise)
            for bad in (saved, original, result, text + "\n", text.replace(origin.ORIGIN, "c"*64),
                        text.replace("command_check_stop", "missing"), text.replace("worker_restored", "old"),
                        text.replace("return_check", "wrong"), text.replace("b51/binding", "b50/binding")):
                with self.assertRaises(ValueError):
                    origin.adapt(bad, leg)


@unittest.skipUnless(os.getenv("CLEAR247_SCALE"), "requires the A43 archive")
class Archive(unittest.TestCase):
    def test_primary(self):
        root = Path(os.environ["CLEAR247_SCALE"]) / "a43"
        if not (root/"closed.json").is_file():
            self.skipTest("requires the A43 closure")

        def read(name):
            return json.loads((root/(name+".json")).read_bytes())

        def digest(name):
            return sha256((root/name).read_bytes()).hexdigest()

        close, cert, bind = read("closed"), read("prelaunch-evidence"), read("binding")
        self.assertEqual(close["proof"], digest("prelaunch-evidence.json"))
        self.assertIn(close["proof"], origin._B53)
        self.assertEqual(bind["pair_proof"], cert["pair_proof"])
        self.assertEqual(cert["pair_proof"], digest("../b52/success-evidence.json"))
        self.assertEqual(read("B"), read("../b52/success-evidence"))
        self.assertEqual(bind["config_origin"], digest("../b52/retire/verify.json"))
        self.assertEqual(origin.ORIGIN, digest("retire/verify.json"))
        self.assertEqual(cert["inventory"], digest("preserved.sha256"))
        names = {path.stem for path in (root/"preserved").iterdir()
                 if path.name.startswith(("before-body", "client-"))}
        names.update(("baseline", "restored", "guard-post", "guard-result", "spent"))
        rows = {name: read("preserved/"+name) for name in names}
        origin._prebody281(cert, close, read("retire/verify")["data"], rows)
