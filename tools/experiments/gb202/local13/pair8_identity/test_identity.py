"""Exercise counter refusals with fabricated connections. Never install a rule."""
import ast
from pathlib import Path
import runpy
import sys
import unittest
from types import SimpleNamespace


HERE = Path(__file__).resolve().parent
ROWS = runpy.run_path(str(HERE.parent / "pair8_front" / "test_eligible.py"))
view, ok, incomplete = (ROWS[k] for k in ("view", "OK", "RECEIVED"))


def extract(path):
    tree = ast.parse(path.read_bytes())
    site = ast.literal_eval(tree.body[1].value)
    names = {"_need", "_ip", "_number", "_field", "front", "_snapshot", "retained",
             "eligible_front", "connections", "cut_and_drain"}
    fns = [fn for fn in ast.parse(site).body if getattr(fn, "name", None) in names]
    assert len(fns) == len(names)
    code = compile(ast.Module(body=fns, type_ignores=[]), "checked_site", "exec")
    if len(tree.body) == 2:
        assert tree.body[0].targets[0].id == "FIXTURE" and ast.literal_eval(tree.body[0].value) is True
        return code, None
    trial = ast.parse("try:\n cut_and_drain({}, 'scope', go)\nexcept Exception:\n pass")
    trial.body[0].handlers = tree.body[-1].body[-1].handlers
    return code, compile(trial, "unit", "exec")


class IdentityTest(unittest.TestCase):
    def exercise(self, last, expected, counter=("bytes_sent", 0), first=ok):
        events, records = [], []
        obs = ROWS["Observation"](view(first))
        obs.close = lambda: events.append("closed")

        def second(*args):
            events.append("second")
            return view(last)

        env = dict(re=ROWS["re"], IPv4Address=ROWS["IPv4Address"], address=ROWS["VIP"],
                   PROXY=ROWS["PID"], NS=ROWS["NS"], go=ROWS["GO"], now=lambda: obs.clock,
                   require_active=obs.active, Admission=lambda: obs, raw_front=obs.raw,
                   direct=lambda: events.append("direct"), rules=lambda peers, scope: peers,
                   ncheck=lambda _, check: self.assertTrue(check), collector=lambda plan: "scope",
                   ac=SimpleNamespace(status=lambda: dict(unknown=False)), text=second,
                   commit=lambda n: self.fail("commit on invalid snapshot"), action="watch",
                   record=lambda k, v: records.append((k, v)), __file__="unit")
        exec(program, env)
        if handler is None:
            with self.assertRaises(ValueError) as caught:
                env["cut_and_drain"]({}, "scope", ROWS["GO"])
            details = vars(caught.exception)
        else:
            with self.assertRaises(SystemExit) as caught:
                exec(handler, env)
            self.assertEqual(caught.exception.code, 1)
            (key, details), = records
            self.assertEqual((key, details["reason"]), ("fault", "ValueError"))
            self.assertIn("_snapshot", [f for f, line in details["places"]])
            allowed = {"at", "reason", "places", "counter", "response_peer"}
            if first != ok:
                self.assertEqual(details["snapshots"], [])
                allowed.add("snapshots")
            self.assertLessEqual(set(details), allowed)
        self.assertEqual(details.get("response_peer"), expected)
        self.assertEqual(details.get("counter"), list(counter) if counter else None)
        self.assertEqual(obs.reads, 1)
        self.assertEqual(events, ["direct", "second", "closed"] if first == ok else ["closed"])
        for secret in (ROWS["CLIENT"], "44000", "sk:", "ino:", ROWS["OWNER"], "5c"):
            self.assertNotIn(secret, repr(details))

    def test_same(self):
        self.exercise(incomplete, "same")

    def test_new_tuple(self):
        self.exercise(ROWS["other"](incomplete), "absent")

    def test_new_cookie(self):
        self.exercise(incomplete.replace("sk:5c", "sk:5d"), "different")

    def test_new_inode(self):
        self.exercise(incomplete.replace("ino:32", "ino:35"), "different")

    def test_duplicate(self):
        self.exercise(ok + " bytes_sent:25", "same", ("bytes_sent", 2))

    def test_missing_ack(self):
        self.exercise(ok.replace(" bytes_acked:25", ""), "same", ("bytes_acked", 0))

    def test_not_drain_mode(self):
        self.exercise(ok.replace("ESTAB", "FIN-WAIT-1"), None, None)

    def test_invalid_owner_no_identity_claim(self):
        self.exercise(incomplete.replace("pid=1234", "pid=1235"), None, None)

    def test_first_read_has_no_reference(self):
        self.exercise(ok, None, ("bytes_acked", 0), incomplete + " bytes_sent:25")


if __name__ == "__main__":
    program, handler = extract(Path(sys.argv.pop(1)))
    unittest.main()
