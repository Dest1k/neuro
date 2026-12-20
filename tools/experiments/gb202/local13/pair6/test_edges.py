"""python -IBS test_edges.py PATH_TO_GUEST

Exercise the guest launch checks with deterministic clocks, simulated files and
a recorder in place of process creation. No guest module initialization runs.
"""

import ast
from contextlib import nullcontext
import hashlib
import json
from pathlib import Path
import re
import sys
import textwrap
from types import MethodType, SimpleNamespace as Box
import unittest

NS = 10**9
METHODS = {"check", "launch_gate", "final_launch"}
FUNCTIONS = {
    "active_local", "after_t", "age_limit", "authorize_c", "boot_ns", "check_edge",
    "delta", "generations", "idle_status", "local_clock", "local_processes",
    "stamp_bound", "status_ok", "take_stage", "ticket",
}
PIN = "8ae2e645b05a7514e6ea913f912e336b22f8c34580470fbb9b627ac17a54ff5c"


def digest(data):
    return hashlib.sha256(data).hexdigest()


def extract(path):
    raw = path.read_bytes()
    lines = raw.splitlines(True)
    tree = ast.parse(raw.decode())
    guard, = [node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "Guard"]
    selected = []
    for name in sorted(FUNCTIONS | METHODS):
        scope = guard if name in METHODS else tree
        node, = [n for n in scope.body if getattr(n, "name", None) == name]
        if type(node) is not ast.FunctionDef or node.decorator_list:
            raise ValueError(name)
        selected.append(b"".join(lines[node.lineno-1:node.end_lineno]))
    if digest(b"\0".join(selected)) != PIN:
        raise ValueError("unreviewed guest functions")
    nodes = []
    for block in selected:
        nodes.extend(ast.parse(textwrap.dedent(block.decode())).body)
    return compile(ast.Module(body=nodes, type_ignores=[]), "<verified>", "exec")


def need(ok, reason):
    if not ok:
        raise RuntimeError(reason)


def encode(value):
    return json.dumps(value, sort_keys=True).encode()


class Files(dict):
    def __truediv__(self, key):
        store = self

        class Entry(str):
            def exists(self):
                return self in store

        return Entry(key)

    def publish(self, src_fd, tmp, dst_fd, target, flags):
        if target in self or flags != 1:
            return -1
        self[target] = self.pop(tmp)
        return 0


class Edges(unittest.TestCase):
    def setUp(self):
        self.fs = Files()
        self.tick = 100 * NS
        self.gap = 0
        self.demand = 0
        self.born = 22
        self.spawns = []
        self.bound = []
        self.drains = 0
        self.on_drain = lambda count: None
        self.status = dict(engine_state="ready", mining_enabled=True, model_hold=False,
                           stop_failed=False, queued=[], active=[], unknown=[],
                           miner_generation=2, runtime_generation=3, benchmark_hold=True,
                           miner_running=False, srb_state="stopped")
        self.plan = dict(issue="test", boot="boot", bound="binding", gen=[2, 3],
                         ref=1000, device="device", authority="auth", event="event",
                         script="script", seal="seal", deadline=1700)
        self.fs["test.intent"] = encode(self.plan)
        self.scope = dict(
            __builtins__=dict(abs=abs, all=all, any=any, dict=dict, int=int, list=list,
                              len=len, min=min, str=str, tuple=tuple, type=type,
                              hasattr=hasattr, setattr=setattr, BaseException=BaseException),
            need=need, digest=digest, re=re, json=json, NS=NS, INITIAL=0, BOUND="binding",
            LOCAL=dict(board=dict(devices=["device"]), instance=digest(b"instance")),
            CONFIG=dict(boot="boot"), BIRTHS=[(1, 22)], P=self.fake_path,
            boot=lambda: "boot", current=lambda n: "inv", now=self.now,
            counter=lambda ad: self.demand, d=self.fs,
            stamp=lambda n, tag: self.fs / (n + "." + tag),
            read=lambda key: json.loads(self.fs[key]),
            os=Box(path=Box(lexists=self.fs.__contains__), urandom=bytes, fsencode=str),
            ac=Box(verify=self.fs.__getitem__, status=self.status.copy, sha=digest,
                   clients=lambda: self.demand, save=self.fs.__setitem__, sync=lambda d: None),
            ct=Box(CDLL=lambda *args, **kw: Box(renameat2=self.fs.publish)),
            b=Box(jbytes=encode), within=lambda params: None, reviewed=lambda n, inv: None,
            pin=lambda: None,
            time=Box(monotonic_ns=lambda: self.tick, monotonic=lambda: self.tick/NS,
                     CLOCK_BOOTTIME=1, clock_gettime_ns=lambda k: self.tick+self.gap,
                     time=lambda: self.now()[0], sleep=self.sleep),
        )
        exec(self.code, self.scope)
        self.api = Box(**self.scope)
        self.ready = dict(t=self.now(), inv="inv", issue="test", boot="boot",
                          end_ns=self.tick+60*NS, plan=digest(self.fs["test.intent"]))
        mark = self.api.stamp_bound(self.ready["t"])
        self.ready["local"] = mark
        self.fs["test.ready"] = encode(self.ready)
        self.tick += NS
        proof = self.api.ticket(self.plan, self.ready, "t", digest(self.fs["test.ready"]), mark)
        self.fs["test.go"] = encode(dict(t=self.now(), ticket=proof))
        self.go = digest(self.fs["test.go"])
        self.fs["test.granted"] = encode(dict(go_sha=self.go))
        self.g = Box(n="test", plan_id=self.plan, gen=(2, 3), live=True, started=False,
                     held=True, fault=None, trial=None, shape="shape", go_hash=self.go,
                     go_until=self.tick+30*NS, serial=nullcontext(), series_end=None,
                     end=160, until=1160, loc=Box(unknown=0), ad=None, nudges=[],
                     board_locked=self.board, local_drain=self.drain, plateau=lambda: None,
                     latch=lambda stage, err: setattr(self.g, "fault", stage),
                     abort=lambda reason: need(False, reason))
        for name in METHODS:
            setattr(self.g, name, MethodType(self.scope[name], self.g))

    def fake_path(self, *parts):
        return Box(read_bytes=lambda: b"instance", read_text=lambda:
                   "1 (test) S " + "0 " * 18 + str(self.born))

    def now(self):
        return [1000 + self.tick/NS, self.tick]

    def sleep(self, seconds):
        self.tick += int(seconds*NS)
        self.assertLess(self.tick, 200*NS)

    def board(self):
        start = self.tick
        self.tick += 10**6
        return start, self.tick, None, [(5000, 60, 0, 0, False)] * 4

    def drain(self, ms):
        self.drains += 1
        self.on_drain(self.drains)

    def launch(self, stage):
        self.api.take_stage(self.g, stage)

        def spawn():
            self.api.check_edge(self.g)
            self.spawns.append(stage)
            return stage

        def begin(t):
            self.fs["test-" + stage + ".start"] = encode(dict(t=t, go=self.go))

        self.g.final_launch("test", "shape", begin, spawn, self.bound.append)

    def clear_t(self, **overrides):
        self.launch("t")
        self.tick += 6 * NS
        self.g.started = False
        self.g.command_end = None
        self.g.held_at = self.tick
        self.g.series_end = self.tick + 5*NS
        self.fs["test-t.stdout"] = b"sample"
        clear = dict(t=self.now(), next=self.api.stamp_bound(self.now()), observed=3, rc=0,
                     start=self.api.read("test-t.start")["t"], out=digest(b"sample"),
                     err=digest(b""))
        clear.update(overrides)
        self.fs["test-t.clear"] = encode(clear)
        self.tick += 10**8
        response = self.api.after_t("test", self.ready, self.plan, self.go)
        challenge = self.api.ticket(self.plan, self.ready, "c",
                                    digest(response["clear"].encode()), clear["next"])
        self.api.authorize_c(dict(self.plan, inv="inv", go=self.go, ticket=challenge))

    def test_pair(self):
        self.clear_t()
        self.launch("c")
        self.assertEqual(self.spawns, ["t", "c"])
        self.assertEqual(self.bound, self.spawns)
        self.assertTrue(self.g.spent_t and self.g.spent_c)

    def test_revocation_after_board(self):
        def revoke(count):
            if count == 2:
                self.fs["REVOKE"] = b""
        self.on_drain = revoke
        with self.assertRaisesRegex(RuntimeError, "lost"):
            self.launch("t")
        self.assertEqual(self.g.fault, "launch")
        self.assertFalse(self.spawns)

    def test_expired_ready(self):
        self.tick = self.ready["t"][1]+10*NS
        with self.assertRaisesRegex(RuntimeError, "expired stage"):
            self.launch("t")
        self.assertFalse(self.spawns)

    def test_expired_clear(self):
        self.clear_t()
        self.tick = self.g.held_at+5*NS
        with self.assertRaisesRegex(RuntimeError, "expired stage"):
            self.launch("c")
        self.assertEqual(self.spawns, ["t"])

    def test_suspend_at_edge(self):
        def pause(count):
            if count == 2:
                self.gap += 20_000_000
        self.on_drain = pause
        with self.assertRaisesRegex(RuntimeError, "suspend"):
            self.launch("t")
        self.assertFalse(self.spawns)

    def test_repeat_stage(self):
        self.clear_t()
        with self.assertRaisesRegex(RuntimeError, "stage identity"):
            self.launch("t")
        self.launch("c")
        with self.assertRaisesRegex(RuntimeError, "stage identity"):
            self.launch("c")
        self.assertEqual(self.spawns, ["t", "c"])

    def test_bad_clear(self):
        with self.assertRaisesRegex(RuntimeError, "bad clear"):
            self.clear_t(out=digest(b"other"))
        self.assertNotIn("test.cgrant", self.fs)
        self.assertEqual(self.spawns, ["t"])

    def test_changed_clear(self):
        self.clear_t()
        self.fs["test-t.clear"] += b" "
        with self.assertRaisesRegex(RuntimeError, "stage identity"):
            self.launch("c")
        self.assertEqual(self.spawns, ["t"])

    def test_last_demand(self):
        def arrive(count):
            if count == 3:
                self.demand = 1
        self.on_drain = arrive
        with self.assertRaisesRegex(RuntimeError, "lost"):
            self.launch("t")
        self.assertFalse(self.spawns)

    def test_generation_change(self):
        self.clear_t()
        self.status["runtime_generation"] += 1
        with self.assertRaisesRegex(RuntimeError, "request or generation"):
            self.launch("c")
        self.assertEqual(self.spawns, ["t"])

    def test_restarted_owner(self):
        self.born += 1
        with self.assertRaisesRegex(RuntimeError, "restarted owner"):
            self.launch("t")
        self.assertFalse(self.spawns)

    def test_changed_grant_at_final_drain(self):
        self.clear_t()
        def replace(count):
            if count == 7:
                self.fs["test.cgrant"] += b" "
        self.on_drain = replace
        with self.assertRaisesRegex(RuntimeError, "changed spend"):
            self.launch("c")
        self.assertEqual(self.spawns, ["t"])


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("usage: python -IBS test_edges.py PATH_TO_GUEST")
    Edges.code = extract(Path(sys.argv.pop()))
    unittest.main()
