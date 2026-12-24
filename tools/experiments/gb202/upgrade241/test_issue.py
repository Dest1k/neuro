# SPDX-License-Identifier: MIT
"""Offline tests. Never import or execute the operator, controller or transport."""
import ast
from hashlib import sha256
import importlib.util
import json
import os
from pathlib import Path, PurePosixPath
import re
from types import SimpleNamespace
import unittest


_spec = importlib.util.spec_from_file_location("upgrade241_issue", Path(__file__).with_name("issue.py"))
issue = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(issue)

ISSUE = os.getenv("UPGRADE241_ISSUE")
SESSION = os.getenv("UPGRADE241_SESSION")
REVIEW = os.getenv("UPGRADE241_REVIEW")


class VirtualPath(PurePosixPath):
    def stat(self):
        return SimpleNamespace(st_nlink=1)

    def glob(self, pattern):
        return iter(())


class Synthetic(unittest.TestCase):
    def setUp(self):
        # Only the new read-only predicates, with a fully synthetic state.
        self.fake = dict(TEAM=VirtualPath("team"), LOCAL=VirtualPath("local"),
                         REVISION241=19, json=json, re=re, ORIGINAL241=issue.ORIGINAL_SHA256,
                         ISOLATED241=issue.ISOLATED_SHA256,
                         os=SimpleNamespace(path=SimpleNamespace(lexists=lambda _: False)))
        exec(issue._CURRENT, self.fake)

    def test_unverified_source(self):
        for data in ("", "pass", None, b"unverified"):
            with self.assertRaises(ValueError):
                issue.adapt(data, 19, 100, 430)

    def test_reply_link_and_receipt(self):
        tag = "SCOPE238-RESULT1"
        eid = "reply-" + tag
        message = dict(kind="CONTROL", sender="sol", recipient="astra", task_id="task",
                       event_id=eid, attempt=1, authority_epoch=5, reply_to="series",
                       ref={"sha256": "hash"})
        receipt = ["received"]
        row = dict(message={"sha256": "hash"})
        path = self.fake["TEAM"] / "queues/astra/inbox" / (eid + ".json")
        state = SimpleNamespace(
            reply="reply", event="series", task="task", sha=lambda _: "hash",
            api=dict(stored_message=lambda *_: (row, message, path),
                     authenticate_raw_reference=lambda *_: "fixture"),
            receipts=lambda *_: receipt,
        )
        check = self.fake["result241"]
        check(state, tag)
        for key, bad in (("kind", "RESULT"), ("authority_epoch", 4), ("reply_to", "other"),
                         ("sender", "other"), ("event_id", "old"), ("attempt", 2)):
            good = message[key]
            message[key] = bad
            with self.assertRaises(AssertionError):
                check(state, tag)
            message[key] = good
        receipt.clear()
        with self.assertRaises(AssertionError):
            check(state, tag)

    def test_predecessor_requires_both_closures(self):
        base = dict(assignment="series", authority="authority", operation="S26-B48-" + "0" * 12)
        issued = dict(base, issued=True, leg="B", binding="pin", version="build")
        closed = dict(base, leg="B", version="build", spent=True, service_verified=True,
                      slot_released=True, final_gateway=dict(open=True, revision=19), retirement="pin")
        worker = dict(base, previous="pin", worker_restored=True, service_verified=True,
                      remaining=0, proof="pin")
        rows = {"issued.json": issued, "closed.json": closed, "worker-closed.json": worker}
        verified = dict(missing=True, released=True, independent=True, total=12345)
        records = {"slot.closed.json": dict(service_available=True, slot_released=True,
                                           remaining=0, spent_preserved="pin"),
                   "returned.json": dict(ok=True, verified=verified, receipt="pin")}

        def read(path, pin=None):
            if path.name == "ledger":
                self.assertEqual(pin, "sealed")
                return b"".join(read(VirtualPath(n)) for n in rows)
            return (json.dumps(rows[path.name]) + "\n").encode()

        s = SimpleNamespace(ledger=VirtualPath("ledger"), closed241="sealed", pending="pending",
                            p=VirtualPath("base"), event="series", msgHash="authority",
                            sha=lambda _: "pin", get=lambda p: records[p.name])
        self.fake["read"] = read
        check = self.fake["predecessor241"]
        check(s)
        for row, key, bad in ((issued, "issued", False), (closed, "slot_released", False),
                              (worker, "remaining", 1), (closed["final_gateway"], "revision", 20),
                              (verified, "released", False), (verified, "independent", False),
                              (verified, "missing", False), (worker, "operation", "other")):
            good = row[key]
            row[key] = bad
            with self.assertRaises(AssertionError):
                check(s)
            row[key] = good
        class Spent(VirtualPath):
            def glob(self, pattern):
                return iter(["spent-S26-G02-example.json"])

        self.fake["LOCAL"] = Spent("local")
        with self.assertRaises(AssertionError):
            check(s)
        self.fake["LOCAL"] = VirtualPath("local")
        self.fake["os"].path.lexists = lambda _: True
        with self.assertRaises(AssertionError):
            check(s)

    def test_only_fix1_can_bind_the_new_digest(self):
        tag = "series-UPGRADE241"
        version = "1" * 64
        refs = {tag: issue.ISOLATED_SHA256, tag + "-FIX1": version}
        pins = {tag: issue.ORIGINAL_SHA256, tag + "-FIX1": "fixed"}
        calls = []

        def control(state, eid, parent):
            calls.append((eid, parent))
            return pins[eid], SimpleNamespace(read_text=lambda: refs[eid])

        self.fake.update(control241=control, current241=lambda s: calls.append("current"),
                         result241=lambda s, t: calls.append(t))
        check = self.fake["mandate"]
        s = SimpleNamespace(event="series", reply="reply")
        self.assertEqual(check(s, version), "fixed")
        self.assertEqual(calls, ["current", "SCOPE238-RESULT1", (tag, "SCOPE238-RESULT1"),
                                 "UPGRADE241-CHECK1", (tag + "-FIX1", "UPGRADE241-CHECK1")])
        for requested, text in ((issue.ISOLATED_SHA256, issue.ISOLATED_SHA256),
                                (version, "a" + version), (version, issue.ISOLATED_SHA256)):
            refs[tag + "-FIX1"] = text
            with self.assertRaises(AssertionError):
                check(s, requested)
        refs[tag + "-FIX1"] = version
        pins[tag] = "changed"
        with self.assertRaises(AssertionError):
            check(s, version)
        pins[tag] = issue.ORIGINAL_SHA256
        self.fake["os"].path.lexists = lambda p: p.name == "reply-UPGRADE241-RESULT1.json"
        with self.assertRaises(AssertionError):
            check(s, version)


@unittest.skipUnless(ISSUE, "provide UPGRADE241_ISSUE")
class Fragment(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = Path(ISSUE).read_bytes().decode()
        cls.generated = issue.adapt(cls.source, 19, 140, 540)

    def test_pins_and_bounds(self):
        for bad in ((True, 150, 500), (1, 16, 500), (0, 100, 500), (1, 100, 0), (1, 100, 1.5)):
            with self.assertRaises(ValueError):
                issue.adapt(self.source, *bad)
        for src in (self.source + "\n", self.generated):
            with self.assertRaises(ValueError):
                issue.adapt(src, 19, 140, 540)

    def test_budget_and_single_use(self):
        text = self.generated
        for token in ("REVISION241=19", "ISSUE241=680", "TOTAL241=540", "budget_s=ISSUE241",
                      "previous_revision=REVISION241", "limit=TOTAL241", "S26-G02-",
                      "astra-scale26-upgrade241-fix1'", "UPGRADE241-FIX1", "UPGRADE241-CHECK1",
                      issue.ORIGINAL_SHA256, issue.ISOLATED_SHA256, "spent-S26-G02-*.json",
                      "UPGRADE241-RESULT1.json", "SCOPE238-RESULT1", "s.reply+'-'+tag",
                      "origin<=clock()<deadline", "operation.encode() not in read(s.ledger)",
                      "pending.samefile(spend)", "outcome['restored'] and outcome['clean']",
                      "s.receipts(eid,'sol',m)", "s.receipts(eid,'astra',m)"):
            self.assertIn(token, text)
        for stale in ("UPGRADE103", "g01", "G01", "b18", "s.new_open()", "GATEWAY102-RESULT1"):
            self.assertNotIn(stale, text)
        self.assertEqual(text.count("    predecessor241(s)\n"), 2)
        self.assertEqual(text.count("ledger_hash=s.append_record("), 1)
        self.assertEqual(text.count("return exchange("), 1)
        guard = "deadline-clock()>=(TOTAL241+16)*NS"
        self.assertEqual(text.count(guard), 3)
        self.assertLess(text.index("window-intent.json"), text.rindex(guard))
        self.assertLess(text.rindex(guard), text.index("return exchange("))
        for remaining, allowed in ((556_000_000_000, True), (555_999_999_999, False)):
            self.assertEqual(eval(guard, dict(deadline=remaining, clock=lambda: 0,
                                              TOTAL241=540, NS=10**9)), allowed)

    @unittest.skipUnless(SESSION and REVIEW, "provide UPGRADE241_SESSION and UPGRADE241_REVIEW")
    def test_session_selection_without_executing_operator(self):
        raw = Path(SESSION).read_bytes()
        review = Path(REVIEW).read_bytes()
        self.assertEqual(sha256(raw).hexdigest(), issue.SESSION_SHA256)
        self.assertEqual(sha256(review).hexdigest(), issue.REVIEW_SHA256)
        # Stop exactly at the compiler boundary. Never execute selected code.
        script = issue._BOOTSTRAP.split("    exec(compile(", 1)[0]
        seen = []

        def read(path, pin):
            seen.append(path.name)
            if path.name == "review.py":
                self.assertEqual(pin, issue.REVIEW_SHA256)
                return review
            self.assertRegex(pin, r"^[0-9a-f]{64}$")

        ns = dict(raw=raw, ast=ast, re=re, TEAM=VirtualPath("team"), scale=VirtualPath("scale"),
                  REVIEW241=issue.REVIEW_SHA256, read=read)
        exec("if True:\n" + script, ns)
        self.assertEqual(len(seen), 3)
        self.assertIn("entry.json", seen)
        compile(ns["selected"], "<session-selection>", "exec")
        selected = ast.unparse(ns["selected"])
        for key in ("command_check_stop", "stop-requests", "role_state", "CANCEL", "REVOKE", "STOP"):
            self.assertIn(key, selected)
        for key in ("re.search", "glob(", "new_open", "start_group", "reply_ok", "sha(ch)"):
            self.assertNotIn(key, selected)


if __name__ == "__main__":
    unittest.main()
