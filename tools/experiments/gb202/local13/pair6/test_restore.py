"""Run with python -IBS test_restore.py PATH_TO_GUEST. All effects are in memory."""

import ast
from contextlib import contextmanager
import hashlib
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest


# Each digest covers one complete UTF-8 definition, including the line ending.
PINS = {
    "return_state": "bb468270bb5d5f1445d5c9ef031d52db60a65866e9a28c0a6e44a3a5cb4da1b6",
    "release_gate": "c0578b6c1daca518144910c059b069e21de7541cf433ab4613014b504a367d3c",
    "verify_return": "b6eb15fe65f56c06d74394c339278baf99babd4eea7a7279e16e8afb0155069f",
    "restore": "150611784422fba419304ce54e778dccd8fb432fc347379c2a7f76c47322171f",
}


def extract(source):
    raw = source.read_bytes()
    lines = raw.splitlines(keepends=True)
    tree = ast.parse(raw.decode("utf-8"))
    definitions = []
    for name, digest in PINS.items():
        found = [node for node in tree.body if getattr(node, "name", None) == name]
        if len(found) != 1 or type(found[0]) is not ast.FunctionDef or found[0].decorator_list:
            raise ValueError(f"expected a single plain definition of {name}")
        node = found[0]
        block = b"".join(lines[node.lineno - 1:node.end_lineno])
        if hashlib.sha256(block).hexdigest() != digest:
            raise ValueError(f"pin mismatch for {name}")
        # Parse only verified bytes, with no module imports or other initializers.
        definitions.extend(ast.parse(block.decode("utf-8")).body)
    return compile(ast.Module(body=definitions, type_ignores=[]), "<verified>", "exec")


def need(ok, reason):
    if not ok:
        raise RuntimeError(reason)


class Restore(unittest.TestCase):
    def setUp(self):
        self.elapsed = 0
        self.locked = False
        self.record = dict(issue="test", inv="run", boot="boot", gen=2, runtime=4, pid=11)
        self.notes = {}
        self.posts = []
        self.inspections = 0
        self.blocked = None
        self.old_pid_alive = False
        self.lost_reply = False
        self.has_record = True
        self.new_pid = 12
        self.held = dict(
            power_commissioned=True, gpu_unknown=False, unknown=[], miner_resume_hold=False,
            benchmark_hold=True, runtime_generation=4, miner_generation=2, active=[],
            queued=[], miner_paused=False, miner_running=False, srb_state="stopped",
        )
        self.running = dict(self.held, benchmark_hold=False, miner_generation=3,
                            miner_running=True, srb_state="running")
        self.observations = [self.running]
        self.clients = 0
        self.frozen = 0
        self.on_release = lambda: None
        self.exit = dict(SERVICE_RESULT="watchdog", EXIT_CODE="killed", EXIT_STATUS="KILL")
        self.scope = dict(
            __builtins__=dict(all=all, any=any, bool=bool, dict=dict, int=int, list=list,
                              min=min, str=str, type=type, Exception=Exception,
                              RuntimeError=RuntimeError),
            os=SimpleNamespace(environ=self.exit),
            time=SimpleNamespace(monotonic=lambda: self.elapsed, sleep=self.sleep),
            now=lambda: self.elapsed, need=need, CONFIG=dict(boot="boot"),
            current=lambda n: "run", owned=lambda n: "run", boot=lambda: "boot",
            ac=SimpleNamespace(lock=self.lock, status=self.status, clients=lambda: self.clients,
                               cli=SimpleNamespace(call=self.post)),
            b=SimpleNamespace(frozen=lambda: self.frozen),
            P=lambda *args: SimpleNamespace(exists=lambda: self.old_pid_alive),
            d=self, read=lambda key: self.record.copy(), save=self.save,
            only=lambda: self.check("group"), pin=lambda: self.check("pin"),
            resident=lambda: self.check("device"),
            kit=SimpleNamespace(cleanuid=lambda: self.check("uid")),
            status_ok=lambda state: self.check("status"),
            generations=lambda s: (s["miner_generation"], s["runtime_generation"]),
            resumed=lambda: self.new_pid, full=self.full, logpath=lambda: None,
            offset=lambda path: 42,
        )
        exec(self.code, self.scope)

    def __truediv__(self, key):
        self.assertEqual(key, "test.hold")
        return SimpleNamespace(exists=lambda: self.has_record)

    @contextmanager
    def lock(self):
        self.assertFalse(self.locked)
        self.locked = True
        try:
            yield
        finally:
            self.locked = False

    def sleep(self, seconds):
        self.elapsed += seconds
        self.assertLess(self.elapsed, 146)

    def check(self, name):
        need(name != self.blocked, "blocked " + name)

    def save(self, key, value):
        self.assertTrue(self.locked)
        name = key.removeprefix("test.")
        self.assertNotIn(name, self.notes)
        self.notes[name] = value
        if name == "release":
            self.on_release()

    def status(self):
        if not self.posts:
            return self.held.copy()
        if len(self.observations) > 1:
            return self.observations.pop(0)
        return self.observations[0].copy()

    def post(self, method, *args, **kwargs):
        self.posts.append((method, self.locked, "release" in self.notes))
        if self.lost_reply:
            raise TimeoutError
        return dict(benchmark_hold=False)

    def full(self):
        self.inspections += 1
        return dict(miner=self.new_pid)

    def restore(self):
        try:
            self.scope["restore"]("test")
        finally:
            self.assertFalse(self.locked)
            if self.posts:
                self.assertEqual(self.posts, [("POST", True, True)])

    def test_watchdog_cleanup(self):
        self.restore()
        self.assertEqual(list(self.notes), ["post", "release", "reply", "restored"])
        self.assertEqual(self.notes["post"]["result"], "watchdog")
        self.assertEqual(self.notes["post"]["exit_status"], "KILL")
        self.assertTrue(self.notes["reply"]["confirmed"])
        self.assertFalse(self.notes["restored"]["deferred"])
        self.assertEqual(self.notes["restored"]["pid"], 12)
        self.assertEqual(self.notes["restored"]["gen"], 3)
        self.assertEqual(self.inspections, 1)

    def test_no_hold_record(self):
        self.has_record = False
        self.restore()
        self.assertEqual(list(self.notes), ["post"])
        self.assertFalse(self.posts)

    def test_missing_cleanup(self):
        for fault in ("group", "uid", "device", "old_pid"):
            with self.subTest(fault=fault):
                self.blocked = fault
                self.old_pid_alive = fault == "old_pid"
                self.notes.clear()
                self.elapsed = 0
                with self.assertRaises(RuntimeError):
                    self.restore()
                self.assertFalse(self.posts)
                self.assertNotIn("release", self.notes)
                self.assertNotIn("restored", self.notes)

    def test_foreign_hold(self):
        self.record["inv"] = "other"
        with self.assertRaises(RuntimeError):
            self.restore()
        self.assertEqual(list(self.notes), ["post"])
        self.assertFalse(self.posts)

    def test_hold_changed_between_gates(self):
        self.on_release = lambda: self.held.update(miner_generation=5)
        with self.assertRaises(RuntimeError):
            self.restore()
        self.assertEqual(list(self.notes), ["post", "release"])
        self.assertFalse(self.posts)
        self.assertGreaterEqual(self.elapsed, 35)
        self.assertLess(self.elapsed, 36)

    def test_original_process_unchanged(self):
        self.held = dict(self.running, miner_generation=2)
        self.new_pid = self.record["pid"]
        self.restore()
        self.assertEqual(list(self.notes), ["post", "unchanged"])
        self.assertFalse(self.posts)

    def test_lost_reply_but_effect_observed(self):
        self.lost_reply = True
        self.observations.insert(0, dict(self.held, benchmark_hold=False))
        self.restore()
        self.assertFalse(self.notes["reply"]["confirmed"])
        self.assertEqual(self.notes["restored"]["gen"], 3)
        self.assertGreater(self.elapsed, 0)

    def test_lost_post_without_effect(self):
        self.lost_reply = True
        self.observations = [self.held]
        with self.assertRaises(RuntimeError):
            self.restore()
        self.assertFalse(self.notes["reply"]["confirmed"])
        self.assertNotIn("restored", self.notes)
        self.assertEqual(self.inspections, 0)

    def test_demand_interrupts_verification(self):
        self.observations = [self.running, dict(self.running, active=[1]),
                             dict(self.running, miner_paused=True),
                             dict(self.running, miner_generation=4)]
        self.restore()
        self.assertEqual(list(self.notes), ["post", "release", "reply", "deferred", "restored"])
        self.assertTrue(self.notes["restored"]["deferred"])
        self.assertEqual(self.notes["restored"]["gen"], 4)
        self.assertEqual(self.inspections, 2)

    def test_clients_still_present_at_timeout(self):
        self.clients = 1
        with self.assertRaises(RuntimeError):
            self.restore()
        self.assertTrue(self.notes["reply"]["confirmed"])
        self.assertTrue(self.notes["pending"]["deferred"])
        self.assertNotIn("restored", self.notes)
        self.assertEqual(self.inspections, 0)
        self.assertGreaterEqual(self.elapsed, 72)
        self.assertLess(self.elapsed, 73)

    def test_same_pid_cannot_prove_restart(self):
        self.new_pid = self.record["pid"]
        with self.assertRaises(RuntimeError):
            self.restore()
        self.assertEqual(self.inspections, 1)
        self.assertNotIn("restored", self.notes)

    def test_generation_regression_after_inspection(self):
        self.observations = [dict(self.running, miner_generation=4), self.running]
        with self.assertRaises(RuntimeError):
            self.restore()
        self.assertEqual(self.inspections, 1)
        self.assertNotIn("restored", self.notes)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("usage: python -IBS test_restore.py PATH_TO_GUEST")
    Restore.code = extract(Path(sys.argv.pop()))
    unittest.main()
