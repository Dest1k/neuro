"""Replay a synthetic controller exchange. The actual sender and native client are never loaded."""
import contextlib
import copy
import hashlib
import io
import json
from pathlib import Path
import runpy
import sys
import tempfile
import time
from types import SimpleNamespace
from unittest.mock import patch

NS = 10**9
HERE = Path(__file__).parent
sha = lambda x: hashlib.sha256(x).hexdigest()


def case(bundle, root, fault):
    op = runpy.run_path(str(root/"tcpack14/operator.py"))
    origin = runpy.run_path(str(HERE/"assemble.py"))["live_ct_archive"](root)
    load = lambda path: json.loads((origin/path).read_bytes())["result"]
    previous = load(sorted(origin.glob("status-*.json"))[-1].name)
    pre, launch = load("preview.json"), load("launch.json")
    c = runpy.run_path(str(bundle/"control.py"))
    manifest = json.loads((bundle/"manifest.json").read_bytes())
    version = sha((bundle/"manifest.json").read_bytes())
    src = (bundle/"guest.py").read_bytes()
    checked = c["checked_ready"](root/"tcpack14/operator.py")
    mark = lambda t,char: dict(start=t,nonce=char*48,bound=manifest["binding"])
    pre.update(boot=manifest["boot"],bound=manifest["binding"],offer=mark(pre["t"][1],"a"))
    pre["history"]["identity"] = c["PAST"]
    a = launch["ready"]
    a.update(boot=pre["boot"],local=mark(a["t"][1],"b"))
    t = previous["stages"]["t"]
    clear = t["clear"]
    clear["next"] = mark(clear["t"][1],"c")
    auth = sha(b"{}")
    calls = []
    def answer(value,stamp):
        now = c["clock"]()
        return dict(start=[100,stamp-NS,stamp-NS],end=[101.1,stamp+NS//10,stamp+NS//10],
                    sent_boot=now-1_300_000_000,received_boot=now,wire_bytes=0,result=copy.deepcopy(value))
    def exchange(cmd,archive,args,guard,record,edge):
        guard()
        edge(c["clock"]())
        name = args["op"]
        calls.append(name)
        if name == "preview":
            row = answer(pre,pre["t"][1])
        elif name == "launch":
            if fault == "cancel-race":
                raise TimeoutError("launch outcome unknown")
            plan = launch["plan"]
            plan.update(pre)
            plan.update({k:args[k] for k in ("event","issue","authority","seal","deadline","metrics")})
            plan["script"] = sha(src)
            a.update(issue=plan["issue"],plan=sha(op["pack"](plan)))
            launch["raw"] = op["pack"](a).decode()
            row = answer(launch,a["t"][1])
        elif name == "grant":
            if fault == "lost-T":
                raise TimeoutError("lost T")
            previous["tags"]["go"]["ticket"] = args["ticket"]
            row = answer(dict(inv=a["inv"],start=t["start"],go=t["start"]["go"],
                              clear=op["pack"](clear).decode()),clear["t"][1])
            if fault == "late-clear":
                row["sent_boot"] -= 6*NS
        elif name == "grant_c":
            if fault == "lost-C":
                raise TimeoutError("lost C")
            previous["tags"]["cgrant"] = dict(ticket=args["ticket"],go=args["go"])
            previous["archive"]["cgrant"] = "mock"
            row = answer(dict(ticket=args["ticket"],inv=a["inv"],grant="mock"),1)
        elif name == "cancel":
            row = answer({},1)
        elif name == "status":
            if fault == "cancel-race" and calls.count("status")==1:
                row = answer(dict(unit="inactive",tags={}),1)
            else:
                row = answer(previous,1)
        elif name == "smoke":
            if fault == "lost-smoke":
                raise TimeoutError("lost smoke")
            row = answer(dict(ok=True,http_status=200),1)
        elif name == "resources":
            row = answer(dict(ready=True,gpu_count=4),1)
        else:
            raise ValueError(name)
        record(row)
        return row

    def fake_read(path, pin=None):
        if path.name == "manifest.json":
            return (bundle/path.name).read_bytes()
        if path.name == "guest.py":
            return src
        if path.name == "binding.json":
            return json.dumps(dict(data=dict(binding=dict(board=dict(devices=[pre["device"]]))))).encode()
        if path.parent.name == "messages":
            return b"{}"
        if path.parent.name == "inbox":
            return json.dumps(dict(message=dict(sha256=auth))).encode()
        if path.parent.name == "issue":
            return path.read_bytes()
        assert pin
        return b""
    def stub(path):
        noop = lambda *a:None
        return {
            "operator.py":dict(history_scope=noop,rates_module=noop,save=op["save"],
                               ADMISSION_PINS={},report=lambda *_:{"fixture":True}),
            "notice.py":dict(validate=lambda a,*_:setattr(a,"native","test")),
            "authority.py":dict(make_guard=lambda *_:noop),
            "preflight.py":dict(preflight=lambda *_:[1,2,3]),
            "wire.py":dict(encode=noop,connection=noop,exchange=exchange),
        }[Path(path).name]
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp).resolve()
        target = base/"authority64/local13/pair6/bundle"
        target.mkdir(parents=True)
        scope = c["run"].__globals__
        deps = dict(read=fake_read,runpy=SimpleNamespace(run_path=stub),HERE=target,
                    checked_ready=lambda _:checked,time=SimpleNamespace(
                        monotonic_ns=time.monotonic_ns,time=time.time,monotonic=time.monotonic,
                        sleep=lambda _:None,clock_gettime_ns=time.clock_gettime_ns,CLOCK_BOOTTIME=time.CLOCK_BOOTTIME))
        with patch.dict(scope,deps),contextlib.redirect_stdout(io.StringIO()):
            try:
                c["run"](base,base/"team/default",base,"ASTRA-SOL-NEURO-LOCAL13-20261221-R1-OFFLINE",version)
            except AssertionError:
                if fault is None:
                    raise
        folder = target.parent/"issue"
        assert (folder/"result.json").exists() == (fault is None)
        assert calls == {
            None:"preview launch grant grant_c status smoke resources",
            "lost-T":"preview launch grant cancel status resources",
            "lost-C":"preview launch grant grant_c cancel status resources",
            "late-clear":"preview launch grant cancel status resources",
            "cancel-race":"preview launch cancel status status resources",
            "lost-smoke":"preview launch grant grant_c status smoke resources",
        }[fault].split(),calls
        for stage,command in (("t","grant"),("c","grant_c")):
            assert (folder/f"spent-{stage}.json").is_file() == (command in calls)
    print("isolated",fault or "pair"," ".join(calls))


if __name__ == "__main__":
    for failure in (None,"lost-T","lost-C","late-clear","cancel-race","lost-smoke"):
        case(Path(sys.argv[1]),Path(sys.argv[2]),failure)
