# SPDX-License-Identifier: MIT
import ast
import os
from pathlib import Path
from types import SimpleNamespace
import unittest

SOURCE = os.environ.get("NEURO_REOPEN517_SOURCE")
if SOURCE:
    root = Path(SOURCE).resolve()
    import sys
    sys.path.insert(0, str(root))
    from pin_guard import Refused, digest, require


def method(path, name, namespace, class_name=None):
    tree = ast.parse(path.read_text())
    parents = tree.body if class_name is None else next(
        node.body for node in tree.body
        if isinstance(node, ast.ClassDef) and node.name == class_name)
    function = next(
        node for node in parents
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name)
    if isinstance(function, ast.AsyncFunctionDef):
        raise AssertionError(name)
    module = ast.fix_missing_locations(ast.Module(body=[function], type_ignores=[]))
    exec(compile(module, str(path), "exec"), namespace)
    return namespace[name]


class Log:
    def __init__(self, operation, owner, on_removed):
        self.rows = {
            "operation": operation,
            "release": dict(inv=owner),
            "held": dict(seal=digest(operation), miner="miner"),
            "removed": {},
            "holding": {},
            "hold-intent": {},
        }
        self.on_removed = on_removed
        self.opened = False

    def read(self, key):
        return self.rows[key]

    def has(self, key):
        return key in self.rows

    def once(self, key, value):
        self.rows[key] = value
        if key == "removed":
            self.on_removed()


class Marker:
    def __init__(self):
        self.present = True

    def unlink(self):
        self.present = False


@unittest.skipUnless(SOURCE, "set NEURO_REOPEN517_SOURCE to the reviewed copies")
class Reopen517Test(unittest.TestCase):
    def setUp(self):
        self.stock_fn = method(root / "stock415.py", "stock", {}, "Stock")
        self.release_hold_fn = method(
            root / "stock415.py", "release_hold", dict(clock=None, time=None, NS=1), "Stock")
        self.reopen_fn = method(root / "access415.py", "reopen", {}, "Access")

    def harness(self, *, confirmation=True, miner_error=False,
                foreign_hold=False, owner_change=False, normal_yield=True):
        op = dict(deadline=1002, gateway=1, generation="generation")
        owner = "owner"
        machine_owner = "other-owner" if owner_change else owner
        state = dict(
            engine_state="ready", mining_enabled=True,
            benchmark_hold=True, model_hold=False, miner_running=False,
            miner_error=miner_error, unknown=False,
            miner_retry_attempt=False, inhibit=False, miner_generation="miner")
        clock = [1000]
        marker = Marker()

        def removed():
            if normal_yield:
                state["miner_running"] = False
                self.user_requests += 1

        log = Log(op, "owner", removed)
        self.user_requests = 0

        def svc(name, key=None):
            if name == "srbminer-workload" and key == "ActiveState":
                return "active" if state["miner_running"] else "inactive"
            if name == "srbmod-gpu":
                return "gov"
            raise AssertionError((name, key))

        def call(method, path, body, *, timeout):
            self.assertEqual(method, "POST")
            self.assertEqual(path, "/unhold-miner")
            self.assertEqual(body, b"{}")
            reply = {"benchmark_hold": not confirmation}
            state["benchmark_hold"] = foreign_hold
            return reply

        ac = SimpleNamespace(status=lambda: state, svc=svc, cli=SimpleNamespace(call=call))
        h = SimpleNamespace(
            ac=ac, gov="gov", check_site=lambda: True,
            machine=lambda: dict(InvocationID=machine_owner),
        )
        paths = SimpleNamespace(hardware=lambda op: True)
        stock = SimpleNamespace(h=h, log=log, paths=paths)
        stock.stock = lambda operation: self.stock_fn(stock, operation)
        stock.release_hold = lambda operation: self.release_hold_fn(stock, operation)

        def sleep(_):
            clock[0] += 0.5 if normal_yield else 15
            if normal_yield:
                state["miner_running"] = True

        namespace = dict(clock=lambda: clock[0], time=SimpleNamespace(sleep=sleep), NS=1)
        self.release_hold_fn.__globals__.update(namespace)
        self.stock_fn.__globals__.update(dict(require=require))
        self.release_hold_fn.__globals__.update(dict(require=require, digest=digest))
        self.reopen_fn.__globals__.update(dict(
            os=SimpleNamespace(path=SimpleNamespace(
                lexists=lambda path: marker.present if path is marker else False)),
            read3=lambda pid, generation: ({"interval": None}, 0, 0),
            reconcile420=SimpleNamespace(guard=lambda *args: True),
            http_check=lambda *args, **kwargs: True,
            CONTROL=object(), NOTICE=object(), MARKER=marker,
            require=require, digest=digest, clock=lambda: clock[0]))
        site = SimpleNamespace(
            release_ready=lambda operation, selected: True,
            clear_direct=lambda operation: True,
            release_hold=stock.release_hold,
            stock=stock.stock,
        )
        access = SimpleNamespace(
            owns=lambda operation: True,
            log=log, h=h, site=site,
        )
        return self.reopen_fn(access, op, owner), log, state

    def test_normal_yield_completes_before_opened(self):
        result, log, _ = self.harness()
        self.assertTrue(result)
        self.assertFalse(log.opened)
        log.opened = True
        self.assertEqual(self.user_requests, 1)
        self.assertTrue(log.has("removed") and log.has("unheld"))

    def test_missing_unhold_confirmation_never_opens(self):
        with self.assertRaises(Refused):
            self.harness(confirmation=False)

    def test_miner_error_never_opens(self):
        with self.assertRaises(Refused):
            self.harness(miner_error=True, normal_yield=False)

    def test_foreign_hold_never_opens(self):
        with self.assertRaises(Refused):
            self.harness(foreign_hold=True, normal_yield=False)

    def test_owner_change_never_opens(self):
        with self.assertRaises(Refused):
            self.harness(owner_change=True)


if __name__ == "__main__":
    unittest.main()
