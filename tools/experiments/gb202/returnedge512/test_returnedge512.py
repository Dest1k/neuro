# SPDX-License-Identifier: MIT
import ast
import os
from pathlib import Path
from types import SimpleNamespace
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

SOURCE = os.environ.get("NEURO_RETURNEDGE512_SOURCE")
if SOURCE:
    root = Path(SOURCE).resolve()
    sys.path.insert(0, str(root))
    sys.path.insert(0, str(root / "kimi"))
    import guardian415 as guardian
    from pin_guard import Refused, digest, require
    import terminal_watch


def method(path, name, namespace):
    tree = ast.parse(path.read_text())
    function = next(node for node in tree.body
                    if isinstance(node, ast.FunctionDef) and node.name == name)
    module = ast.fix_missing_locations(ast.Module(body=[function], type_ignores=[]))
    exec(compile(module, str(path), "exec"), namespace)
    return namespace[name]


class Model:
    def __init__(self, directory):
        self.dir = Path(directory)

    def has(self, key):
        return (self.dir / (key + ".json")).exists()

    def read(self, key):
        if key == "opened":
            return dict(at=900)
        if key == "recovery":
            return dict(seal="seal", at=800)
        raise KeyError(key)


@unittest.skipUnless(SOURCE, "set NEURO_RETURNEDGE512_SOURCE to the reviewed copies")
class ReturnEdge512Test(unittest.TestCase):
    def setUp(self):
        self.wait_model = method(
            root / "kimi" / "handoff420.py", "wait_model",
            dict(os=os, digest=digest, require=require,
                 verify_link=lambda log, model: {"seal": "seal"},
                 terminal_watch=terminal_watch,
                 g=SimpleNamespace(clock=lambda: 1000)))
        self.guard453 = method(
            root / "kimi" / "trial437.py", "guard453", {})

    def eventfd(self):
        fd = os.eventfd(0, os.EFD_CLOEXEC | os.EFD_NONBLOCK)
        self.addCleanup(os.close, fd)
        return fd

    def test_late_opened_after_eventfd_returns_without_timer_wait(self):
        with tempfile.TemporaryDirectory() as directory:
            model = Model(directory)
            bind = dict(wake=guardian.clock() + 1_000_000_000)
            trigger = dict(bind=digest(bind), events=["model"])
            log = SimpleNamespace(
                read=lambda key: bind if key == "gw-bind" else trigger,
                has=lambda key: False)
            (model.dir / "recovery.json").write_text("{}\n")
            finished = self.eventfd()
            calls = []

            def current():
                calls.append(1)

            def publish():
                time.sleep(0.01)
                os.eventfd_write(finished, 1)
                time.sleep(0.04)
                (model.dir / "opened.json").write_text("{}\n")

            threading.Thread(target=publish).start()
            start = time.monotonic()
            result = self.wait_model(log, model, finished, trigger, current)
            self.assertEqual(result, "opened")
            self.assertLess(time.monotonic() - start, 0.8)
            self.assertEqual(len(calls), 2)

    def test_preserved_and_orphan_terminal_types(self):
        for key in ("preserved", "orphan-obs"):
            with self.subTest(key=key), tempfile.TemporaryDirectory() as directory:
                model = Model(directory)
                finished = self.eventfd()

                def publish():
                    time.sleep(0.01)
                    os.eventfd_write(finished, 1)
                    time.sleep(0.03)
                    (model.dir / (key + ".json")).write_text("{}\n")

                threading.Thread(target=publish).start()
                terminal_watch.wait(model, finished, guardian.clock() + 1_000_000_000)
                self.assertTrue(model.has(key))

    def test_missing_terminal_is_timeout_not_success(self):
        with tempfile.TemporaryDirectory() as directory:
            model = Model(directory)
            finished = self.eventfd()
            with self.assertRaisesRegex(Refused, "deadline"):
                terminal_watch.wait(model, finished, guardian.clock() + 50_000_000)
            self.assertFalse(model.has("opened"))

    def test_existing_terminal_returns_immediately(self):
        with tempfile.TemporaryDirectory() as directory:
            model = Model(directory)
            (model.dir / "opened.json").write_text("{}\n")
            start = time.monotonic()
            terminal_watch.wait(model, self.eventfd(), guardian.clock() + 1_000_000_000)
            self.assertLess(time.monotonic() - start, 0.2)

    def test_first_error_is_recorded_before_join_and_not_masked(self):
        for join_error in (False, True):
            with self.subTest(join_error=join_error), \
                    tempfile.TemporaryDirectory() as gateway_dir, \
                    tempfile.TemporaryDirectory() as model_dir:
                events = []

                class Log:
                    def __init__(self, directory):
                        self.dir = Path(directory)

                    def once(self, key, value):
                        events.append(key)

                class Child:
                    def join(self):
                        events.append("join")
                        if join_error:
                            raise RuntimeError("join failure")
                        return 0

                class Resident:
                    def __init__(self, source, until, edges):
                        self.child = Child()

                    def start_resident(self, owner, finished):
                        return b"A"

                    def join(self):
                        return self.child.join()

                namespace = dict(
                    os=os,
                    win=SimpleNamespace(covers=lambda **edges: True),
                    g=SimpleNamespace(clock=lambda: 1),
                    start443=SimpleNamespace(Resident=Resident),
                    require=require,
                    supervise=lambda **kwargs: (_ for _ in ()).throw(
                        RuntimeError("first failure")),
                )
                guard = method(root / "kimi" / "trial437.py", "guard453", namespace)
                gateway_log = Log(gateway_dir)
                with mock.patch.dict(sys.modules, {
                        "start443": SimpleNamespace(Resident=Resident)}):
                    with self.assertRaisesRegex(RuntimeError, "first failure"):
                        guard(
                            server=None, controller_unit="controller", worker_unit="worker",
                            gateway_log=gateway_log, log=Log(model_dir), until=2,
                            edges=dict(wake=3), render=lambda **kwargs: b"resident",
                            start_worker=lambda: None, make=lambda: None,
                            start_controller=None,
                        )
                self.assertEqual(events, ["gw-first-error", "join"])


if __name__ == "__main__":
    unittest.main()
