"""Offline inventory checks. No guest imports or site access."""
import ast
from concurrent.futures import ThreadPoolExecutor
import hashlib
from pathlib import Path
import re
import runpy
import sys
import threading
import time
from types import SimpleNamespace
import unittest

prepare = runpy.run_path(str(Path(__file__).with_name("intent_overlap.py")))["prepare"]
SOURCE_SHA = "90dd2367de0075ae8ff57108be772b0da3917a03de49b3f5c961e1bd4003cbeb"
ISSUE = "bc55-" + "0" * 24
GUEST = None


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def definitions(source):
    return {f.name: f for f in ast.walk(ast.parse(source))
            if isinstance(f, ast.FunctionDef) and f.name in
            ("history_idle", "check_services_and_demand", "handoff")}


class Inventory(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if GUEST is None:
            raise unittest.SkipTest("run with the trusted PAIR10 guest path")
        raw = GUEST.read_bytes()
        if hashlib.sha256(raw).hexdigest() != SOURCE_SHA:
            raise ValueError("use the trusted PAIR10 input")
        cls.original = raw.decode("utf-8")
        cls.candidate = prepare(cls.original)
        funcs = definitions(cls.candidate)
        cls.code = compile(ast.Module(body=list(funcs.values()), type_ignores=[]),
                           "<inventory>", "exec")

    def setUp(self):
        self.steps = []
        self.table = {}
        self.reject = None
        self.match = None
        self.rc = 1
        self.sync = None
        self.pause = None
        self.done = threading.Event()
        self.uid_checks = 0
        self.state = object()
        keys = "closed refused archived expired success deferred refusal12".split()
        scope = dict(ac=SimpleNamespace(run=self.system), need=require, re=re,
                     kit=SimpleNamespace(cleanuid=self.uid),
                     sp=SimpleNamespace(run=self.processes, PIPE=-1, DEVNULL=-3),
                     ThreadPoolExecutor=ThreadPoolExecutor, time=time,
                     monotonic_ns=time.monotonic_ns, _bc_elapsed=self.table,
                     H_OLD="old", H_PIN={k: {"name": k} for k in keys})
        exec(self.code, scope)
        self.scope = scope
        self.idle = scope["history_idle"]

    def step(self, key):
        self.steps.append(key)
        if key == self.reject:
            raise TimeoutError(key)

    def uid(self):
        self.uid_checks += 1
        self.step("uid" + str(self.uid_checks))

    def system(self, command, op, *args, timeout):
        self.assertEqual((command, timeout), ("systemctl", 1))
        self.step(op)
        if op == "show":
            return "\n\n".join(f"Id={unit}\nActiveState=inactive\nSubState=dead\n"
                               "Job=\nMainPID=0\nControlPID=0" for unit in args[2:])
        if self.sync and op == "list-jobs":
            self.sync.wait(2)
        if op == self.match:
            return "sol-cycle1-bc55-foreign.service"
        return "sol-cycle1-" + ISSUE + ".service" if op == "list-units" else ""

    def processes(self, args, **kw):
        self.assertEqual(args[:2], ["pgrep", "-f"])
        self.assertEqual(kw, dict(timeout=1, stdout=-1, stderr=-3))
        self.step("scan")
        if self.sync:
            self.sync.wait(2)
        self.order("scan")
        return SimpleNamespace(returncode=self.rc)

    def order(self, name):
        if self.pause == name:
            self.assertTrue(self.done.wait(2))
        self.step(name + "-end")
        self.done.set()

    def archive(self):
        self.step("archive")
        self.order("archive")
        return self.state

    def intent(self):
        return self.idle(ISSUE, "intent", lambda: self.step("demand"), archive=self.archive)

    def test_only_inventory_changes(self):
        self.assertEqual(prepare(self.original), self.candidate)
        def strip(text):
            span = ast.get_source_segment(text, definitions(text)["history_idle"])
            return text.replace(span, "")
        self.assertEqual(strip(self.original), strip(self.candidate))

    def test_wrong_input(self):
        for src in (self.candidate, self.original.replace("250_000_000", "250_000_001"),
                    self.original.replace("list-jobs", "list-timers")):
            with self.assertRaises(ValueError):
                prepare(src)

    def test_serial(self):
        for phase in ("hold", "grant"):
            self.setUp()
            self.assertIsNone(self.idle(ISSUE, phase))
            self.assertEqual(self.steps, ["uid1", "show", "list-jobs", "list-units", "scan", "scan-end"])
            self.assertFalse(self.table)

    def test_preview_disallows_current_unit(self):
        for phase in ("preview", "launch"):
            with self.assertRaisesRegex(RuntimeError, "foreign service"):
                self.idle(ISSUE, phase)

    def test_bad_scope(self):
        with self.assertRaises(RuntimeError):
            self.idle(ISSUE, "grant", lambda: None, archive=self.archive)
        with self.assertRaises(RuntimeError):
            self.idle(ISSUE, "intent", archive=self.archive)
        with self.assertRaises(RuntimeError):
            self.idle(ISSUE, "intent", lambda: None)
        self.assertNotIn("archive", self.steps)

    def test_overlap_after_first_join(self):
        self.sync = threading.Barrier(2)
        self.assertIs(self.intent(), self.state)
        self.assertEqual(sorted(self.steps[:3]), ["demand", "show", "uid1"])
        self.assertEqual([x for x in self.steps[3:] if x not in ("scan", "scan-end")],
                         ["list-jobs", "list-units", "uid2", "archive", "archive-end"])
        self.assertEqual(self.steps.count("scan"), 1)
        for key in ("services_end", "demand_end"):
            self.assertLessEqual(self.table[key], self.table["joined"])
        for begin, end in (("scan", "idle"), ("archive_start", "archive_end")):
            self.assertLessEqual(self.table["joined"], self.table[begin])
            self.assertLessEqual(self.table[begin], self.table[end])
            self.assertLessEqual(self.table[end], self.table["archive_joined"])

    def test_both_completion_orders(self):
        for slow, fast in (("scan", "archive"), ("archive", "scan")):
            self.setUp()
            self.pause = slow
            self.assertIs(self.intent(), self.state)
            self.assertLess(self.steps.index(fast + "-end"), self.steps.index(slow + "-end"))
            self.assertIn("archive_joined", self.table)

    def test_first_join_failure(self):
        for key in ("uid1", "show", "demand"):
            self.setUp()
            self.reject = key
            with self.assertRaisesRegex(TimeoutError, key):
                self.intent()
            self.assertTrue(set(self.steps) <= {"uid1", "show", "demand"})

    def test_second_join_failure(self):
        for key in ("list-jobs", "list-units", "uid2", "archive", "scan"):
            self.setUp()
            self.reject = key
            with self.assertRaisesRegex(TimeoutError, key):
                self.intent()
            self.assertNotIn("archive_joined", self.table)
            if key not in ("scan", "archive"):
                self.assertNotIn("archive", self.steps)

    def test_foreign_work(self):
        for op in ("list-jobs", "list-units"):
            self.setUp()
            self.match = op
            with self.assertRaisesRegex(RuntimeError, "foreign service"):
                self.intent()
            self.assertNotIn("archive", self.steps)

    def test_match_error_or_signal(self):
        for rc in (0, 2, -9):
            self.setUp()
            self.rc = rc
            with self.assertRaisesRegex(RuntimeError, "history worker"):
                self.intent()
            self.assertNotIn("archive_joined", self.table)


    def handoff(self, first, final, cancel=False):
        # The real handoff function runs up to the mock POST boundary. The
        # clock and every site dependency are local test doubles.
        now = [17]
        def check():
            if "marker" in self.steps:
                if cancel:
                    raise RuntimeError("cancelled")
                now[0] = 17 + final

        def save(key, rec):
            if key.endswith(".hold"):
                self.step("marker")

        def history(n, phase, demand):
            now[0] = 17 + first
            return self.idle(n, phase, demand, archive=self.archive)

        def post(*args, **kwargs):
            self.step("POST")
            raise RuntimeError("mock boundary")

        def noop(*args):
            pass

        g = SimpleNamespace(check=check, end=120, local_drain=noop, stock_pid=99,
                            serial=threading.Lock(), board_locked=lambda: [17],
                            plan_id={"boot": "boot", "history": self.state}, gen=[7, 1],
                            shape="synthetic")
        self.scope.update(boot=lambda: "boot", resumed=lambda: 99, limits=noop,
                          history_check=noop, history_snapshot=history,
                          time=SimpleNamespace(monotonic_ns=lambda: now[0], monotonic=lambda: 0),
                          idle_status=noop, ac=SimpleNamespace(run=self.system, status=noop,
                                                              cli=SimpleNamespace(call=post)),
                          now=lambda: [0, now[0]], save=save, NS=10**9)
        self.scope["handoff"](ISSUE, "test", g)

    def test_marker_before_abort(self):
        with self.assertRaisesRegex(RuntimeError, "stale attempt"):
            self.handoff(60_000_000, 250_000_001)
        self.assertIn("marker", self.steps)
        self.assertNotIn("POST", self.steps)

    def test_stale_first_check(self):
        with self.assertRaisesRegex(RuntimeError, "stale prehold"):
            self.handoff(250_000_001, 250_000_001)
        self.assertNotIn("marker", self.steps)
        self.assertNotIn("POST", self.steps)

    def test_recall_after_marker(self):
        with self.assertRaisesRegex(RuntimeError, "cancelled"):
            self.handoff(1, 2, cancel=True)
        self.assertIn("marker", self.steps)
        self.assertNotIn("POST", self.steps)

    def test_inclusive_limit(self):
        with self.assertRaisesRegex(RuntimeError, "mock boundary"):
            self.handoff(250_000_000, 250_000_000)
        self.assertEqual(self.steps[-2:], ["marker", "POST"])

    def test_no_post_on_work_or_inventory_failure(self):
        for key in ("scan", "list-jobs", "list-units", "uid2", "archive"):
            self.setUp()
            self.reject = key
            with self.assertRaisesRegex(TimeoutError, key):
                self.handoff(1, 2)
            self.assertNotIn("marker", self.steps)
            self.assertNotIn("POST", self.steps)


def offline(event, args):
    if event.startswith(("socket.", "subprocess.", "os.system", "os.exec", "os.spawn")):
        raise RuntimeError("offline test")


if __name__ == "__main__":
    sys.addaudithook(offline)
    GUEST = Path(sys.argv.pop(1))
    unittest.main()
