"""PATH61. Temporary peer data and synthetic VM responses. No client, driver or network."""
import ast
from contextlib import redirect_stdout
from copy import deepcopy
from io import StringIO
import json
import os
from pathlib import Path
import runpy
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
LAB = HERE.parent / "isolate64"
Admission = runpy.run_path(str(LAB/"gateway_admission3.py"))["Admission"]
Barrier = runpy.run_path(str(LAB/"gateway_witness3.py"))["Barrier"]
def verified_return(draft):
    def extract(path):
        source = path.read_text()
        fn, = [node for node in ast.parse(source).body
               if getattr(node, "name", "") == "verify_reopened"]
        return ast.get_source_segment(source, fn)

    body = extract(draft/"window.py")
    old = extract(HERE/"pair8/return_check.py")
    assert body == old.replace("opened + 175*ns)", 'opened + 175*ns, env["post_start"] + 175*ns)')
    return fx["load"](body, "recovery.py")["verify_reopened"]


fx = runpy.run_path(str(HERE/"test_operation.py"))
NS = 10**9
digest = fx["digest"]
pack = lambda obj: json.dumps(obj, separators=(",", ":"), allow_nan=False).encode()


def setup(bundle, peer_file, operator, draft):
    # Only import the two hash-checked host units. Never import or execute the VM image.
    source = {n: (bundle/n).read_bytes() for n in ("authority.py", "control.py")}
    units = fx["adapt"]["prepare"](source)
    # Confirm byte identity with the operator copy before exercising its host path.
    for old, new in (("PAIR8-WINDOW1-READY10","PAIR8-WINDOW1-READY11"),
                     ("local13/pair8j","local13/pair9"),
                     ("local13-pair8-window10","local13-pair9-v1")):
        assert units["control.py"].count(old.encode()) == 1
        units["control.py"] = units["control.py"].replace(old.encode(), new.encode())
    for name in source:
        assert units[name] == (draft/name).read_bytes(), name
    raw = (draft/"session.py").read_bytes()
    assert digest(raw) == "57035c760ee7936c3a5f75e5f2888b6c1ffd5e6298190082117b912f1206e134"
    control = fx["load"](units["control.py"], "control.py")
    checked = control["checked_ready"](operator)
    peer = peer_file.read_bytes()
    assert digest(peer) == "104129cc9eeb5c0aa1323c783a675868836819d3e8975543e032827f283ebca1"
    fx["Operation"].setUp.__globals__.update(
        peer=fx["load"](peer, "peer.py"), ctrl=control,
        auth=fx["load"](units["authority.py"], "authority.py"))
    return control, checked, raw, verified_return(draft)


def scenario(case, fault):
    root, event = case.home, case.event
    private = root/case.briefs/"pair9"
    here = private/"bundle"
    here.mkdir(parents=True)
    folder = private/"issue"
    session = fx["load"](session_data, "session.py")
    session["time"] = SimpleNamespace(sleep=lambda _: None)
    gate = Admission()
    uid = "e"*32
    lease = (10*NS, 170*NS)
    calls, measurements = [], []
    original_read = controller["read"]
    now = [9*NS]
    inv, device = "d"*32, "1"*64
    bound = "2"*64
    start = 16*NS
    def mark(t, key):
        return dict(start=t, nonce=key*48, bound=bound)

    def stamp(t):
        return [t/NS, t, t]

    def snapshot(at, pending=0):
        return json.loads(pack(dict(gate.snapshot(gate.interval, pending), at=at, pid=42, generation=uid)))

    # Real counters with history, an admitted upload, pending delivery and a 503.
    gate.finish(gate.decide(lambda: (None, None))[0], True)
    upload, _ = gate.decide(lambda: (None, None))
    before = snapshot(now[0])
    barrier = Barrier(42, uid, before, now[0]-1, now[0]+1)
    def closed(at, pending=0):
        return barrier.observe(snapshot(at, pending), at-1, at+1, lease)

    pre = dict(gen=[2, 4], boot="boot", bound=bound, device=device, t=stamp(start),
               offer=mark(start,"a"), history=dict(identity=controller["PAST"], consumed_grant="3"*64))
    def ready(plan):
        return dict(boot=pre["boot"], issue=plan["issue"], plan=digest(pack(plan)),
                    shape="1536x5120", gen=pre["gen"], devices=[0], guarded=list(range(4)),
                    foreign=int(fault=="miner-remains"), inv=inv, t=stamp(20*NS),
                    cards=[[8192, 76 if fault=="hot" else 60, 0, 0, 0] for _ in range(4)],
                    hold=17*NS, held_at_ns=18*NS, first_cool_end_ns=19*NS,
                    last_cool_start_ns=20*NS, end_ns=70*NS, local=mark(20*NS,"b"))

    def recovery(issue):
        # The gateway reopens before independent service verification.
        gate.observe(None)
        x = [93*NS]
        row = dict(closed=False, entry=dict(start=lease[0]), opened=dict(at=x[0]))
        row["guest-exit"] = dict(locked=True, outcome="timeout" if fault=="no-exit" else "post")
        row["gateway-open"] = dict(at=x[0]-1)
        def record(key, value):
            assert key not in row
            row[key] = value
        def measure():
            measurements.append(True)
            if fault == "lost-smoke":
                raise TimeoutError
            x[0] += 2*NS
            return 200
        env = dict(clock=lambda:x[0], record=record, stock=lambda:True, post_start=91*NS,
                   measure=measure, verify=lambda code:code==200)
        try:
            verify_reopened(issue, lease[0], env)
        except TimeoutError:
            assert fault=="lost-smoke"
        if fault == "no-exit":
            row["unconfirmed"] = True
        else:
            row["done"] = dict(at=x[0]+1)
        return row

    go = "4"*64
    clear = dict(start=stamp(21*NS), end=stamp(23*NS), t=stamp(24*NS), observed=2,
                 rc=0, err=digest(b""), out=digest(b"synthetic"), next=mark(24*NS, "c"),
                 pid=35, ppid=23, birth=32, parent_birth=21)
    tags = dict(hold=dict(gen=2, pid=13, inv=inv), post=dict(inv=inv, t=stamp(31*NS)),
                reply=dict(confirmed=False), release=dict(t=stamp(32*NS), inv=inv),
                restored=dict(inv=inv, gen=3, pid=14, kv=3719907, t=stamp(92*NS)))
    def exchange(cmd, packet, args, monitor, record, edge):
        monitor()
        edge(controller["clock"]())
        name = args["op"]
        calls.append(name)
        t = 0
        if name == "arm":
            case.extra()
            out = dict(inv=inv)
        elif name == "cut":
            assert gate.decide(lambda:(lease,503)) == (None,503)
            assert not closed(11*NS)
            gate.finish(upload, True)
            assert not closed(12*NS, 1)
            assert closed(13*NS)
            out = dict(at=13*NS, start=lease[0], gen=pre["gen"])
        elif name == "preview":
            t, out = start, pre
        elif name == "launch":
            if fault=="lost-launch":
                raise TimeoutError
            t = 20*NS
            plan = dict(pre, script=digest(b"guest"), start_ns=start+1)
            plan.update({k:args[k] for k in ("event","issue","authority","seal","deadline","metrics")})
            r = ready(plan)
            out = dict(plan=plan, ready=r, raw=pack(r).decode())
        elif name == "grant":
            t = 24*NS
            assert gate.decide(lambda:(lease,503)) == (None,503) and closed(22*NS)
            tags["go"] = dict(ticket=args["ticket"])
            if fault in ("lost-T","lost-cancel"):
                raise TimeoutError
            if fault == "bad-clear":
                clear["observed"] = 1
            if fault == "stop-C":
                fx["write"](root/"stop-requests"/(case.task+"--1.json"), b"{}")
            out = dict(inv=inv, go=go, start=dict(t=clear["start"],go=go,mode="t"),
                       clear=pack(clear).decode())
        elif name == "grant_c":
            if fault=="lost-C":
                raise TimeoutError
            tags.update(cgrant=dict(ticket=args["ticket"],go=go),granted=dict(go_sha=go))
            out = dict(inv=inv,ticket=args["ticket"],grant="test")
        elif name == "cancel":
            if fault == "lost-cancel":
                raise TimeoutError
            out = {}
        elif name == "status":
            if fault == "lost-status":
                raise TimeoutError
            out = dict(unit="inactive",miner="running",engine="ready",hold=False,tags=tags,
                       archive=dict(cgrant="test"),stages=dict(t=dict(clear=clear)))
        elif name == "reopen":
            out = recovery(args["issue"])
            final.update(out)
        elif name == "readback":
            out = final
        else:
            raise AssertionError(name)
        row = dict(result=deepcopy(out), start=stamp(t-NS), end=stamp(t+NS//10),
                   sent_boot=controller["clock"]()-(7*NS if fault=="late-C" and name=="grant" else 12*NS//10))
        record(row)
        return row

    final = {}
    manifest = dict(schema="local13-pair9-v1",operator=controller["OP"],
                    binding=bound, inputs="test",boot=pre["boot"], files={"window.py":"test"})
    def read(path, pin=None):
        if path.name=="binding.json":
            return pack(dict(data=dict(binding=dict(board=dict(devices=[device])))))
        if path.name=="manifest.json":
            return pack(manifest)
        if path.name in ("guest.py","window.py"):
            return b"guest"
        if path.parent.name in ("inbox","messages","issue"):
            return original_read(path,pin)
        assert pin
        return b""

    ignore = lambda *a: None
    def load(path):
        return {
            "authority.py":dict(make_guard=lambda *_: lambda:case.verify()[:2]),
            "notice.py":dict(validate=lambda a,*_:setattr(a,"native","test")),
            "operator.py":dict(ADMISSION_PINS={},rates_module=ignore,save=fx["save"],
                               report=lambda *_:dict(synthetic=True)),
            "session.py":session,
            "preflight.py":dict(preflight=lambda *_:[]),
            "wire.py":dict(encode=ignore,connection=ignore,exchange=exchange),
        }[Path(path).name]
    scope = controller["run"].__globals__
    deps = dict(read=read,HERE=here,runpy=SimpleNamespace(run_path=load),
                checked_ready=lambda _:checked,scoped_history=lambda *_:ignore)
    # The real CLI exits once per attempt. Release its directory lock here
    # so this test process can model independent fresh attempts.
    locks = []
    def track(path, flags):
        assert path == private.parent
        locks.append(os.open(path, flags))
        case.addCleanup(os.close, locks[-1])
        return locks[-1]
    deps["os"] = SimpleNamespace(**{**vars(os), "open":track})
    with patch.dict(scope, deps), redirect_stdout(StringIO()):
        try:
            controller["run"](root,root,root,event,fx["SEAL"])
        except (AssertionError,RuntimeError,ValueError):
            if fault is None:
                raise
    assert len(locks) == 1
    if fault not in (None, "no-exit", "lost-smoke"):
        assert calls.count("cancel")==1 and calls.index("cancel") < calls.index("reopen"), calls
    assert calls.count("status")==1 and calls.count("launch")==1, calls
    assert calls.count("reopen")==len(measurements)==1 and gate.interval is None, calls
    assert (folder/"result.json").exists() == (fault is None), calls
    assert (private.parent/"gpu0-inflight.json").exists() == (fault is not None)
    for stage, name in (("t","grant"),("c","grant_c")):
        assert calls.count(name)<=1
        assert (folder/f"spent-{stage}.json").exists() == (name in calls)
    return calls


class Rehearsal(unittest.TestCase):
    def test_path(self):
        for fault, reached in (
            (None,"grant_c"), ("miner-remains","launch"), ("hot","launch"),
            ("lost-launch","launch"), ("lost-T","grant"), ("bad-clear","grant"),
            ("stop-C","grant"), ("late-C","grant"), ("lost-C","grant_c"),
            ("lost-smoke","grant_c"), ("no-exit","grant_c"),
            ("lost-status","grant_c"), ("lost-cancel","grant"),
        ):
            with self.subTest(fault=fault):
                case = fx["Operation"]()
                case.briefs = "authority64/local13"
                case.setUp()
                try:
                    calls = scenario(case,fault)
                finally:
                    case.doCleanups()
                self.assertEqual([x for x in calls if x in ("launch","grant","grant_c")][-1],reached)
                print(fault or "synthetic", *calls)

    def test_return_under_demand(self):
        # The gateway is open. Vary only the presence of a new request.
        site = ast.literal_eval(ast.parse((draft/"window.py").read_bytes()).body[1].value)
        scope = {}
        for name, pin in (
            ("stock", "5af288ee9c31ccf218ff02069a624cb35f1ee74c63f08a2bab68864ce96eb2e0"),
            ("status_ok", "5959360cd4993d4a8e15eec68fc2f965bfe2ac2b19a3091d897cb52abb7a1d3a"),
        ):
            fn, = [n for n in ast.parse(site).body if getattr(n, "name", "") == name]
            block = ast.get_source_segment(site, fn)
            self.assertEqual(digest(block.encode()), pin)
            exec(block, scope)
        state = dict(engine_state="ready", mining_enabled=True, model_hold=False,
                     stop_failed=False, active=[], queued=[], benchmark_hold=False,
                     gpu_unknown=False, unknown=[], miner_resume_hold=False,
                     miner_running=True, srb_state="running", miner_paused=False)
        scope.update(ac=SimpleNamespace(status=lambda:state, clients=lambda:0),
                     need=self.assertTrue, PROXY=42, APPGEN="f"*32,
                     b=SimpleNamespace(frozen=lambda:0), identities=lambda:None,
                     resumed=lambda:123, sp=SimpleNamespace(DEVNULL=None,
                         run=lambda *a, **kw:SimpleNamespace(returncode=1)))

        for case, elapsed, probes in (("quiet", 2, 1), ("brief", 12.4, 1),
                                     ("continuous", 130, 0), ("after", 175, 1)):
            with self.subTest(case=case):
                t, count, evidence = 10*NS, 0, {}
                def sleep(seconds):
                    nonlocal t
                    t += round(seconds*NS)

                def measure():
                    nonlocal count
                    count += 1
                    sleep(2)
                    return True

                def current(*args):
                    active = (case=="continuous" or (case=="brief" and t<20*NS)
                              or (case=="after" and count>0))
                    return [dict(interval=None, active=int(active), pending=0)]

                scope["read3"] = current
                env = dict(clock=lambda:t, post_start=10*NS, record=evidence.__setitem__,
                           stock=scope["stock"], measure=measure, verify=bool, sleep=sleep)
                if case in ("continuous", "after"):
                    with self.assertRaises(TimeoutError):
                        verify_reopened("bc55-"+"a"*24, NS, env)
                    self.assertIn("return-unconfirmed", evidence)
                else:
                    verify_reopened("bc55-"+"a"*24, NS, env)
                    self.assertIn("verified", evidence)
                self.assertEqual(count, probes)
                self.assertEqual(t-10*NS, round(elapsed*NS))


if __name__ == "__main__":
    assert __debug__ and sys.flags.isolated and sys.flags.dont_write_bytecode
    os.umask(0o077)
    draft = Path(sys.argv[4])
    controller, checked, session_data, verify_reopened = setup(*map(Path,sys.argv[1:]))
    unittest.main(argv=[sys.argv[0]])
