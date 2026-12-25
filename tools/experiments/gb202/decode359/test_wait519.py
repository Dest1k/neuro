# SPDX-License-Identifier: MIT
"""Observe the unhold boundary with a fake clock and service only."""
import ast
import os
from pathlib import Path
from types import SimpleNamespace
import unittest


class Refused(Exception):
    pass


def require(test, reason):
    if not test:
        raise Refused(reason)


def replay(src, demand_until, running_at, *, deadline=120, slack=15,
           change_at=None, read_cost=0, queue=False, failure=None):
    now = [0.0]
    calls, records = [], []
    op = dict(deadline=deadline, coverage_slack=slack)
    owner = lambda: "other" if change_at is not None and now[0] >= change_at else "C"
    rows = {"hold-intent": {}, "release": {"inv": "C"}, "removed": {},
            "held": {"seal": "seal", "miner": "miner"}}

    def once(key, value):
        require(key not in rows, "duplicate write")
        rows[key] = value
        records.append(key)

    def send(method, route, body, *, timeout):
        calls.append((method, route))
        return {"benchmark_hold": False}

    def status():
        busy = now[0] < demand_until
        state = dict(benchmark_hold=not calls, miner_generation="miner",
                     miner_running=bool(calls) and now[0] >= running_at,
                     engine_state="ready", mining_enabled=True, model_hold=False,
                     miner_retry_attempt=0, miner_error="", unknown=[], inhibit=False,
                     active=["q"] if busy and not queue else [],
                     queued=["q"] if busy and queue else [])
        if calls and failure:
            state.update(failure)
        return state

    def svc(unit, *args):
        if not args:
            return "regulator"
        return "active" if status()["miner_running"] else "inactive"

    def sleep(delta):
        require(0 < delta <= 0.5, "unexpected sleep")
        now[0] += delta

    def hardware(_):
        if status()["miner_running"]:
            now[0] += read_cost
        return True

    ac = SimpleNamespace(status=status, cli=SimpleNamespace(call=send), svc=svc)
    site = SimpleNamespace(check_site=lambda: True, ac=ac, gov="regulator",
                           machine=lambda: {"InvocationID": owner()})
    log = SimpleNamespace(once=once, has=rows.__contains__, read=rows.__getitem__)
    tree = ast.parse(src)
    cls = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "Stock")
    funcs = [node for node in cls.body if isinstance(node, ast.FunctionDef)
             and node.name in ("stock", "release_hold")]
    ns = dict(digest=lambda _: "seal", require=require, clock=lambda: now[0]*10**9,
              NS=10**9, time=SimpleNamespace(sleep=sleep))
    exec(compile(ast.Module(body=funcs, type_ignores=[]), "<stock>", "exec"), ns)
    obj = SimpleNamespace(h=site, log=log, paths=SimpleNamespace(hardware=hardware))
    obj.stock = lambda op: ns["stock"](obj, op)
    try:
        ok = ns["release_hold"](obj, op)
    except Refused as error:
        if str(error) != "unsafe miner release":
            raise
        ok = False
    require(calls == [("POST", "/unhold-miner")], "not one release")
    require(records == ["unhold-intent", "unheld"], "wrong release journal")
    return ok, now[0]


@unittest.skipUnless(os.environ.get("NEURO_STOCK_SOURCE"), "requires isolated candidate source")
class DemandBoundary(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.src = Path(os.environ["NEURO_STOCK_SOURCE"]).read_text()

    def test_long_demand_and_idle(self):
        for queue in (False, True):
            with self.subTest(queue=queue):
                self.assertEqual(replay(self.src, 35, 45, queue=queue), (True, 45))

    def test_brief_demand_cannot_consume_the_whole_window(self):
        ok, end = replay(self.src, 1, 200)
        self.assertFalse(ok)
        self.assertTrue(30 <= end <= 31)

    def test_keep_the_finish_reserve(self):
        self.assertEqual(replay(self.src, 125, 130), (False, 105))

    def test_no_demand_keeps_start_limit(self):
        self.assertEqual(replay(self.src, 0, 40), (False, 30))

    def test_new_owner_at_first_healthy_sample(self):
        self.assertFalse(replay(self.src, 2, 5, change_at=5)[0])

    def test_sample_completes_after_limit(self):
        self.assertFalse(replay(self.src, 0, 29.5, read_cost=1)[0])

    def test_faults_do_not_buy_time(self):
        for fault in (dict(unknown=["q"]), dict(miner_error="failed"),
                      dict(benchmark_hold=True), dict(model_hold=True),
                      dict(inhibit=True), dict(mining_enabled=False)):
            with self.subTest(fault=fault):
                self.assertEqual(replay(self.src, 35, 45, failure=fault), (False, 0))


if __name__ == "__main__":
    unittest.main()
