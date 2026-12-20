"""Verify the sealed candidate with the original TCPACK14 guards and inert fixtures."""
import ast
from contextlib import nullcontext
from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path
import runpy
import sys
import tempfile
import textwrap
from types import SimpleNamespace as NS

prep = runpy.run_path(str(Path(__file__).with_name("prepare.py")))
fn, require = prep["function"], prep["require"]
api = prep["trial"]
Sample, Request, Release = (api[k] for k in ("Sample", "Request", "Release"))
MS = api["MS"]


def receipt_checks(guest, obs, reject):
    """Run the automatic startup and log-origin checks with synthetic file/service answers."""
    import datetime
    import re
    from types import SimpleNamespace as Obj
    text = ast.literal_eval(ast.parse(guest).body[2].value)
    cfg = obs["binding"]
    model = cfg["services"]["server-model"]["props"]
    gate = cfg["gate"]
    unit = dict(model)
    g = Obj(owner=gate["owner"], seq=gate["seq"])
    origin = "2001-01-01T00:00:00+00:00"
    a = dict(schema=1, boot="boot", seq=g.seq, cid="test", owner=g.owner,
             gate=gate["digest"], started=origin)
    def service(name, prop):
        return {"Wants":"pre post", "After":"pre", "Before":"post",
                "UnitFileState":"enabled", "ActiveState":"inactive"}[prop]
    class Stub:
        def __init__(self, path): self.path = path
        def __truediv__(self, name): return Stub(name)
        def resolve(self): return self
        def __eq__(self, other): return self.path == other.path
        def is_symlink(self): return True
        def stat(self): return Obj(st_uid=0, st_mode=0o600)
        def read_bytes(self): return "fixture"
    def proof(p):
        return {"gate":gate["digest"], g.owner+".json":gate["proof_sha"]}[p.path]
    def logs(argv, **kwargs):
        require(argv[3] == "978307200", "wrong startup time")
        return Obj(stdout=b"48/48 GPU KV cache size: 3,719,907 Application startup complete", stderr=b"")
    fixture = dict(data=Stub("data"), system=Stub("units"), app=Stub("app"), deps=Stub("deps"),
                   names=("pre","post"), digests={"file":"fixture"},
                   pg=Obj(Gate=lambda *args, **kw: Obj(**kw)), q=Obj(cid="test"), datetime=datetime,
                   store=Obj(ensure_clean=lambda: None, read=lambda: g, file=Stub("gate")),
                   h=Obj(machine=lambda: unit, check_install=lambda x: None, ROLE=None,
                         ca=Obj(inspect=lambda _: dict(State=dict(StartedAt=origin, OOMKilled=False)))),
                   host=Obj(boot=lambda:"boot", power=lambda: True), sha=lambda x: x,
                   ac=Obj(svc=service, verify=proof, status=lambda: "service"),
                   read=lambda p: "ok" if p.path=="accepted.json" else a,
                   dataclasses=Obj(asdict=lambda _: "ok"), docker=Obj(check=lambda *args: (True,"running")),
                   sp=Obj(run=logs), out=lambda *args:None, re=re, checked_archive=lambda:None)
    for n in ast.parse(text).body:
        if isinstance(n, ast.Assign) and getattr(n.targets[0], "id", None) in (
                "SEQUENCE","MODEL_PID","OWNER","GATE_SHA","RECEIPT_SHA"):
            fixture[n.targets[0].id] = ast.literal_eval(n.value)
    for name in ("target","state","current","logstats","logcheck"):
        exec(fn(text, name), fixture)
    require(fixture["current"]() == "service" and fixture["logcheck"]()["ok"], "startup")
    def check():
        try:
            fixture["current"]()
        except AssertionError as exc:
            raise ValueError("receipt refused") from exc
    for name in ("boot", "owner", "seq", "cid", "started", "gate"):
        saved = a[name]
        a[name] = "changed"
        reject("receipt-"+name, check)
        a[name] = saved


def run(root, record, identity):
    # Reconstruct first. Never execute arbitrary text supplied as a candidate.
    raw = record.read_bytes()
    require(prep["sha"](raw) == identity["inputs"], "receipt digest")
    obs = json.loads(raw)["data"]
    guest, host, key = prep["prepare"](root, obs, identity["device"], identity["machine"],
                                       identity["boot"])
    require((prep["sha"](guest.encode()), prep["sha"](host.encode()), key)
            == (identity["hash"], identity["op"], identity["binding"]), "sealed candidate")
    config = ast.literal_eval(ast.parse(guest).body[1].value)
    old = ast.literal_eval(ast.parse((root/"tcpack14/guest.py").read_text()).body[0].value)
    require(old["boot"] == identity["old"] != config["boot"], "boot mismatch")
    now = obs["binding"]
    counter = []
    def reject(name, job):
        try:
            job()
        except ValueError:
            counter.append(name)
        else:
            raise AssertionError(name)

    receipt_checks(guest, obs, reject)
    for name in ("boot", "owner", "board", "pid", "startup"):
        bad = deepcopy(obs)
        a = bad["binding"]
        if name == "boot":
            a["boot"] = old["boot"]
        if name == "owner":
            a["gate"]["owner"] = "0"*32
        if name == "board":
            a["board"]["devices"].reverse()
        if name == "pid":
            a["services"]["inference-auth-proxy"]["birth"] += 1
        if name == "startup":
            a["gate"]["receipt"] = False
        reject(name, lambda: prep["binding"](bad, old, identity["device"],
                                             identity["machine"], identity["boot"]))

    # CPU-only substitutes for the service reads made by pin() and clock_ok().
    class PathStub:
        def __init__(self, path): self.path = path
        def __truediv__(self, name): return PathStub(name)
        def exists(self): return "synchronized" in self.path
        def is_file(self): return self.path.endswith(".active")

    class Fixture:
        boot = config["boot"]
        synced = False
        sequence = now["gate"]["seq"]
        def run(self, cmd, arg, unit, *rest, **kw):
            if cmd == "timedatectl":
                return "NTP=yes\nNTPSynchronized="+("yes" if self.synced else "no")
            require(cmd == "systemctl" and arg == "show", "unexpected operation")
            return "\n".join(f"{k}={v}" for k, v in now["services"][unit]["props"].items())

    f = Fixture()
    empty = lambda *args: None
    status = dict(engine_state="ready", mining_enabled=True, model_hold=False,
                  stop_failed=False, queued=[], active=[], unknown=[], benchmark_hold=True,
                  miner_running=False, srb_state="stopped", miner_generation=71, runtime_generation=3)
    ac = NS(run=f.run, verify=empty, p=None, clients=lambda: 0, status=lambda: status)
    gate = lambda q, mode, owner, seq: (mode, owner, seq)
    ev = NS(store=NS(ensure_clean=empty, read=lambda: ("service", now["gate"]["owner"], f.sequence)),
            pg=NS(Gate=gate), q=None)
    ns = dict(need=require, ac=ac, ev=ev, CONFIG=config, boot=lambda: f.boot,
              P=PathStub, w=PathStub("w"), os=NS(path=NS(lexists=lambda p: False)),
              h=NS(home=PathStub("home"), trial=PathStub("trial")), NS=1000*MS,
              BOUND=key)
    for name in ("pin", "clock_ok", "status_ok", "generations", "idle_status", "counter",
                 "return_state"):
        exec(fn(guest, name), ns)
    exec(fn(host, "bind4_operator"), ns)
    ns["pin"]()
    f.sequence += 1
    reject("old-sequence", ns["pin"])
    f.sequence -= 1
    reject("NTP-unconfirmed", ns["clock_ok"])
    f.synced = True  # simulated positive control only
    ns["clock_ok"]()
    f.boot = old["boot"]
    reject("old-boot-pin", ns["pin"])
    reject("old-boot-clock", ns["clock_ok"])
    f.boot = config["boot"]
    bind = ns["bind4_operator"]
    reject("stale-operator", lambda: bind(None, "other", 7, "offline-sim", api["Trial"]))
    reject("non-fixture", lambda: bind(None, key, 7, "production", api["Trial"]))

    guard, = [node for node in ast.parse(guest).body
              if isinstance(node, ast.ClassDef) and node.name == "Guard"]
    method, = [m for m in guard.body if getattr(m, "name", "") == "final_launch"]
    lines = guest.splitlines(keepends=True)
    exec(textwrap.dedent("".join(lines[method.lineno-1:method.end_lineno])), ns)
    rec = dict(gen=71, runtime=3)
    stock = dict(status, miner_generation=72, benchmark_hold=False, power_commissioned=True,
                 gpu_unknown=False, miner_resume_hold=False, miner_paused=False,
                 miner_running=True, srb_state="running")
    require(ns["return_state"](stock, rec, 71, 0, 0) == "inspect", "unverified return")
    require(ns["return_state"](stock, rec, 71, 0, 1) == "deferred", "demand return")
    reject("no-restart", lambda: ns["return_state"](dict(stock, miner_generation=71), rec, 71, 0, 0))

    def exercise(mode, path):
        pair = "offline-sim"
        t = bind(path, key, 7, pair, api["Trial"])
        point = Sample(1000*MS, 3300*MS, key, 7)
        t.fixture(pair, point)
        started = []
        sample = lambda: point
        ns["time"] = NS(monotonic=lambda: point.boot_ns/1e9, monotonic_ns=lambda: point.boot_ns)
        ns["now"] = lambda: (0, point.boot_ns)
        for stage in ("T", "C"):
            ask = Request(pair, stage, point, "test-"+stage)
            t.change(ask, sample, "request")
            if mode == "busy":
                status["active"] = [1]
            def sample_board():
                free = 4095 if mode == "memory" else 4096
                temp = 76 if mode == "temperature" else 75
                return (point.boot_ns, point.boot_ns, 0, [(free, temp, 0, 0, 0)]*4)
            pending = []
            def final():
                nonlocal point
                if mode == "revoke":
                    t.change(ask, sample, "revoke")
                if mode == "pause":
                    point = replace(point, outside_ns=point.outside_ns+410*MS)
                pending.append(t.change(ask, sample, "edge"))
                if mode == "after-edge":
                    point = replace(point, outside_ns=point.outside_ns+410*MS)
                if mode == "commit-late":
                    point = replace(point, boot_ns=point.boot_ns+100*MS)
                if mode == "demand":
                    g.ad.count = lambda: 1
            g = NS(serial=nullcontext(), check=empty, fault=None, trial=None, held=True,
                   started=False, launch_gate=empty, end=50, gen=(71, 3), local_drain=empty,
                   board_locked=sample_board, loc=NS(unknown=0), ad=NS(count=lambda: 0),
                   go_until=30000*MS, latch=empty, abort=lambda why: require(False, why))
            ns.update(bind4_spend=lambda _: t.change(ask, sample, "spend"), bind4_interlock=final,
                      bind4_witness=lambda: t.change(ask, sample, "witness", pending[0]))
            try:
                # The only callback records a string. No subprocess, service or GPU.
                ns["final_launch"](g, pair, "1536x5120", empty, lambda: started.append(stage), empty)
            except ValueError:
                require(mode != "ok" and not started, "unexpected call")
                status["active"] = []
                state, used = t.inspect()
                require(used == (() if mode == "busy" else ("T",)), "wrong consumption")
                if state != "REVOKED":
                    reject("terminal-"+mode, lambda: t.change(ask, sample, "revoke"))
                return
            require(mode == "ok" and len(pending) == 1, "negative fixture advanced")
            point = replace(point, boot_ns=point.boot_ns+6200*MS,
                            outside_ns=point.outside_ns+6200*MS)
            proof = Release(pending[0], point.boot_ns-MS, point.boot_ns, point.outside_ns,
                            True, True)
            t.change(ask, sample, "finish", proof)
            point = replace(point, boot_ns=point.boot_ns+2000*MS,
                            outside_ns=point.outside_ns+2000*MS)
        require(started == ["T", "C"] and t.inspect() == ("CLOSED", ("T", "C")), "order")

    with tempfile.TemporaryDirectory() as tmp:
        modes = ("ok", "busy", "memory", "temperature", "revoke", "pause", "commit-late", "demand", "after-edge")
        for mode in modes:
            exercise(mode, Path(tmp)/mode)
    print("original checks and synthetic launch paths", len(modes), "physical launches", 0)
    print("refusals", ", ".join(counter))


if __name__ == "__main__":
    root, record, ident = map(Path, sys.argv[1:])
    run(root, record, json.loads(ident.read_text()))
