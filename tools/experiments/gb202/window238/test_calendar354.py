# SPDX-License-Identifier: MIT
"""Simulate local exchanges in a temporary directory. Never run an operator."""
import ast
from contextlib import contextmanager
from copy import deepcopy
from functools import partial
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
from tools.experiments.gb202.window238 import calendar354 as cal, site116_archive as history
from tools.experiments.gb202.window238 import test_unissued354 as mock

u = cal.u


def config(site):
    last = dict(at=8, admitted=100, completed=99, refused=3, revision=7, unknown=0,
                pid=site["PROXY"], generation=site["APPGEN"], interval=None, open=True)
    return dict(site, last_seen=last, floor={"revision": 7})


@contextmanager
def exchange(reason):
    with tempfile.TemporaryDirectory() as tmp:
        case = mock.Case(Path(tmp), reason)
        try:
            site = case.plan.cfg
            case.p.classify = partial(cal.classify, config(site), site, mock.diagnosis)
            for phase in u.STEPS[:4]:
                case.prepare(phase)
                case.next(phase)
            data = mock.observation(site, reason)
            data["first"].update(admitted=101, completed=100, refused=3)
            data["last"].update(admitted=102, completed=102, refused=4)
            check = dict(program=case.operation, stamp=124, conflicts=mock.diagnosis(data["rows"], 112),
                         elapsed_ns=12345678)
            yield case, data, check
        finally:
            os.close(case.fd)


def store(case, data, check):
    mock.mock_call(case.issue, "calendar", mock.CAL, data)
    mock.store(case.issue / "calendar-check.json", check)


class Decision(unittest.TestCase):
    def test_decision_before_return(self):
        for reason in ("hot", "bits", "timers", "pass"):
            with self.subTest(reason=reason), exchange(reason) as (case, data, check):
                store(case, data, check)
                if reason == "pass":
                    cal.record(case.p, case.fd, data, check)
                    self.assertTrue((case.q / "issuing.json").is_file())
                    self.assertFalse((case.q / "refused.json").exists())
                else:
                    with self.assertRaisesRegex(RuntimeError, "calendar refusal"):
                        cal.record(case.p, case.fd, data, check)
                    record = u.get(case.q / "refused.json")
                    self.assertEqual(record["reason"], "timers" if reason == "timers" else "stock")
                    self.assertFalse((case.q / "issuing.json").exists())
                    # No closure until both independent observations are supplied.
                    with self.assertRaises(ValueError):
                        case.p.settled()
                    for phase in u.STEPS[5:]:
                        case.prepare(phase)
                        case.next(phase)
                    self.assertTrue(case.p.settled())
                with self.assertRaises(ValueError):
                    cal.record(case.p, case.fd, data, check)
                self.assertFalse(any((case.f / key).exists() for key in
                                     ("intent.json", "issued.json", "closed.json", "returned.json")))
                self.assertEqual(case.ledger.read_bytes(), b'{"example":1}\n')

    def test_null_is_not_absence(self):
        for reason in ("hot", "timers", "pass"):
            with exchange(reason) as (case, data, check):
                store(case, data, None)
                case.p.classify = partial(u.classify351, case.plan.cfg, mock.diagnosis)
                with self.assertRaisesRegex(ValueError, "malformed calendar check"):
                    case.next("issuing" if reason == "pass" else "refused")
                self.assertFalse((case.q / "refused.once").exists())

    def test_incomplete_or_conflicting_input(self):
        changes = (
            lambda d, k: d.pop("first"), lambda d, k: d.update(last=None),
            lambda d, k: d["first"].update(read_ns=50_000_000),
            lambda d, k: d["first"].update(at=8), lambda d, k: d["last"].update(admitted=50),
            lambda d, k: d["last"].update(unknown=1), lambda d, k: d["first"].update(revision=8),
            lambda d, k: d["last"].update(refused=2), lambda d, k: d["last"].update(completed=True),
            lambda d, k: d.update(grant=True), lambda d, k: d.update(rows=[]),
            lambda d, k: d["thermal351"].update(extra=1),
            lambda d, k: d["thermal351"]["cards"][1].update(celsius=0),
            lambda d, k: d["thermal351"]["cards"][1].update(thermal=True),
            lambda d, k: k.update(elapsed_ns=8_000_000_000), lambda d, k: k.pop("elapsed_ns"),
            lambda d, k: k.update(conflicts=[{}]), lambda d, k: k.update(stamp=False))
        for reason in ("hot", "pass"):
            with exchange(reason) as (case, data, check):
                for i, change in enumerate(changes):
                    d, k = deepcopy(data), deepcopy(check)
                    change(d, k)
                    with self.subTest(reason=reason, i=i), self.assertRaises(ValueError):
                        case.p.classify(d, k)
                with self.assertRaises(ValueError):
                    case.p.classify(data, None)
                with self.assertRaises(ValueError):
                    case.p.classify({k: data[k] for k in cal.FIELDS}, check)

    def test_saved_and_local_must_agree(self):
        with exchange("hot") as (case, data, check):
            store(case, data, check)
            for d, k in ((data, check | dict(stamp=125)), (data | dict(begin=49999), check)):
                with self.assertRaisesRegex(ValueError, "different calendar copies"):
                    cal.record(case.p, case.fd, d, k)
            self.assertFalse((case.q / "refused.json").exists())


@unittest.skipUnless(os.getenv("WINDOW238_SCALE"), "private archive")
class Archive(unittest.TestCase):
    def test_all_placements(self):
        scale = Path(os.environ["WINDOW238_SCALE"])
        j = scale.parents[1]
        ledger = j.parent / "ledger.jsonl"
        folders = [p for p in scale.glob("b[0-9]*") if (p / "placement").is_dir()]
        self.assertIn(scale / "b24", folders)
        folders = [f for f in folders if int(f.name[1:]) <= 64]
        self.assertEqual(len(folders), 59)
        self.assertFalse(history.site116_ok(scale / "b23", j, ledger))
        self.assertFalse(history.site116_ok(scale / "b24", j, ledger.with_suffix(".missing")))
        for f in folders:
            with self.subTest(name=f.name):
                self.assertEqual(history.issued_ok(f, j, ledger), f.name != "b24")
                self.assertEqual(history.site116_ok(f, j, ledger), f.name == "b24")

    @unittest.skipUnless(os.getenv("WINDOW238_KIT342"), "private package")
    def test_original_tree_from_actual_delivery(self):
        scale = Path(os.environ["WINDOW238_SCALE"])
        kit = Path(os.environ["WINDOW238_KIT342"]) / "B"
        raw = u.raw(kit / "delivery83.py")
        self.assertEqual(u.sha(raw), "035e552f5346ecffb39619a2c33dd8e045eb3ba9fba9e5004d4ee54a47e2bd34")
        uid, = [ast.literal_eval(node.value) for node in ast.parse(raw).body if isinstance(node, ast.Assign)
                and getattr(node.targets[0], "id", None) == "UID"]
        package = {p.name: u.raw(p) for p in (kit / "package").iterdir()}
        spec = {name: [len(blob), u.sha(blob)] for name, blob in package.items()}
        self.assertEqual(u.digest(spec), "0e5fcdf552acf716d04296a5a8b89322100581f916b70138da1115287e1e0bf8")
        raw = u.raw(scale / "b64/delivery.json")
        self.assertEqual(u.sha(raw), "af9d09245515667f48d3bd698b0dfedc600a12857487e17d2405a9a8cb122715")
        sent = json.loads(raw)["receipt"]
        expected = u.original_items(sent, spec, uid)
        self.assertEqual(len(expected), 36)
        self.assertEqual({name for name, row in expected.items() if row[-1] is None}, set(u.DIRS))
        with self.assertRaises(ValueError):
            u.original_items(sent, spec, uid + 1)

    def test_new_source_matches_the_offline_diagnostic(self):
        scale = Path(os.environ["WINDOW238_SCALE"])
        diag = scale / "calendar351"
        def read(name, pin):
            raw = (diag / name).read_bytes()
            self.assertEqual(u.sha(raw), pin)
            return raw
        script = read("calendar351.inc", "ec2f2f077441de6d45ef9a61539b70b3a9c43dd0687d0a64fe6bd5a162dfc734")
        data = json.loads(read("calendar351.json",
                              "19d46ca2f6dce59d4e6e26964aba81e39784192b6842050ad1f8ce27ea6e4419"))["data"]
        sender = json.loads(read("sender.json",
                                "5d2db943b00905f0efeff5ac0bab635e176dcd1051ca6862cf114a4d233592ff"))
        order = read("../ranks110.json", "f53ae0e958301b273ce728a566e5d90d461f2f3a4f7ed8dec207fb3451972cdd")
        pins = json.loads(order)["data"]["uuids"]
        pid, gen, floor = ast.literal_eval(script.decode().split("proxy,gen,floor=")[1].splitlines()[0])
        site = dict(boot=data["boot"], instance=data["instance"], PROXY=pid, APPGEN=gen, revision=floor["revision"])
        cfg = dict(site, physical_uuids=pins, floor=floor,
                   last_seen=dict(floor, pid=pid, generation=gen, interval=None, open=True))
        src = (scale / "a54/controller.py").read_text()
        tail = src[src.index("def calendar_code(cfg):"):]
        cal.session._pin(tail, "77459b07f549b1b6fd5815c0c353bedfd9dbd13dd9d32288b2757ffe26b940ad")
        ns = {}
        exec(compile(tail, "<calendar-source-only>", "exec"), ns)
        original = ns["calendar_code"](cfg)
        reader = cal.access_reader(script)
        self.assertTrue(cal.render(original, cfg, pins, site, reader) == script)
        with self.assertRaises(ValueError):
            cal.render(original, cfg, pins, site, reader + b" ")
        with self.assertRaises(ValueError):
            cal.render(original, cfg, pins, site | dict(PROXY=pid+1), reader)
        # Test agreement on a simulated timer list, never classify the old sample for issuance.
        check = dict(program="synthetic", stamp=10, conflicts=[], elapsed_ns=sender["sender_ns"])
        self.assertEqual(cal.classify(cfg, site, lambda rows, t: [], data, check), "pass")

    @unittest.skipUnless(os.getenv("WINDOW238_KIT342") and os.getenv("WINDOW238_OPERATOR"), "private template")
    def test_inner_order_and_unchanged_issuance(self):
        source = (Path(os.environ["WINDOW238_KIT342"]) / "B/session81.py").read_text()
        operator = Path(os.environ["WINDOW238_OPERATOR"]).read_text()
        code = cal.builder(source, operator)
        original = cal.session._assemble_verified(cal.calendar351.adapt(source, "B", operator), operator)
        anchors = ("verified_delivery(folder)", "_pair_link(folder,bind,last)", "issue.mkdir(",
                   "calendar354.render(", "track.advance(fd,'calendar')", "submit('calendar',code,8)",
                   "_calendar281(last,b.cfg,calendar)", "hits=ctl['diagnosis']", "save(issue/'calendar-check.json'",
                   "calendar354.record(", "if hits:raise", "_check351(", "new_open();continuity()",
                   "ctl['check_age'](t,stamp(),'spend')", "save(folder/'intent.json',meta)", "ledger_hash=append_record(")
        order = [code.index(s) for s in anchors]
        self.assertEqual(order, sorted(order))
        self.assertEqual(code[order[-4]:], original[original.index(anchors[-4]):])
