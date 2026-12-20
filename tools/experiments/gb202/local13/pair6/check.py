"""Offline private verification. No imports of the live guest, peer, native session or transport."""
import ast
import copy
import hashlib
import json
from pathlib import Path
import runpy
import sys
import tempfile
import time
from types import SimpleNamespace
from unittest.mock import patch

HERE = Path(__file__).parent
NS = 10**9
failures = []


def reject(label, job):
    try:
        job()
    except (AssertionError, ValueError, RuntimeError, FileExistsError, TimeoutError):
        failures.append(label)
    else:
        raise AssertionError("accepted "+label)


def main(root, private, bundle):
    assert __debug__ and sys.flags.isolated and sys.flags.dont_write_bytecode
    builder = runpy.run_path(str(HERE/"assemble.py"))
    manifest = json.loads((bundle/"manifest.json").read_bytes())
    version = hashlib.sha256((bundle/"manifest.json").read_bytes()).hexdigest()
    with tempfile.TemporaryDirectory() as tmp:
        other = Path(tmp)/"repeat"
        builder["build"](root,private,other)
        assert sorted(p.name for p in bundle.iterdir()) == sorted(p.name for p in other.iterdir())
        for p in other.iterdir():
            assert p.read_bytes() == (bundle/p.name).read_bytes()
    src = (bundle/"guest.py").read_bytes()
    obs = json.loads((private/"binding.json").read_bytes())["data"]
    boot = manifest["boot"]
    # Reuse the same isolated receipt fixtures. Account for the fixture-only
    # leading line in the BIND4 AST. No module-level code is executed.
    fixture = runpy.run_path(str(HERE.parent/"bind4/rehearse.py"))
    fixture["receipt_checks"]("pass\n"+src.decode(),obs,reject)
    older = root/"tcpack14"
    config = ast.literal_eval(ast.parse((older/"guest.py").read_bytes()).body[0].value)
    board = obs["binding"]["board"]["devices"][0]
    machine = obs["binding"]["instance"]
    def verify(s):
        return builder["P"]["binding"](s, config, board, machine, boot)
    verify(obs)
    for key in ("boot","instance","board","owner","start","birth","generation","revoked","inflight"):
        s = copy.deepcopy(obs)
        a = s["binding"]
        if key in ("boot","instance"):
            a[key] = "changed"
        if key == "board":
            a["board"]["devices"].reverse()
        if key == "owner":
            a["gate"]["owner"] = "0"*32
        if key == "start":
            a["gate"]["receipt"] = False
        if key == "birth":
            a["board"]["workers"][0][3] = 0
        if key == "generation":
            s["start"]["gen"][0] += 1
        if key in ("revoked","inflight"):
            a["revoke" if key == "revoked" else key] = True
        reject(key,lambda:verify(s))

    c = runpy.run_path(str(bundle/"control.py"))
    w = runpy.run_path(str(bundle/"wire.py"))
    op = runpy.run_path(str(older/"operator.py"))
    c["admission_pins"](op["ADMISSION_PINS"])
    op["history_scope"]("LOCAL13-OFFLINE","0"*64)
    op["rates_module"]()
    folder = builder["live_ct_archive"](root)
    load = lambda name: json.loads((folder/name).read_bytes())["result"]
    previous = load(sorted(folder.glob("status-*.json"))[-1].name)
    assert c["returned"](previous) == "stock"
    for key in ("pending","post-failure"):
        s = copy.deepcopy(previous)
        s["tags"][key] = {}
        assert c["returned"](s) == "unconfirmed"
    missing = copy.deepcopy(previous)
    del missing["tags"]["post"]
    assert c["returned"](missing) == "unconfirmed"
    unchanged = copy.deepcopy(previous)
    del unchanged["tags"]["release"]
    unchanged["tags"]["unchanged"] = {}
    assert c["returned"](unchanged) == "unchanged"

    # A local fixture derived from a closed trace. No real channel acceptance
    # or transferable event. Exercise both ends of all record formats.
    fixture = load("launch.json")
    pre = load("preview.json")
    pre.update(bound=manifest["binding"],boot=boot)
    tick = pre["t"][1]
    mark = lambda t,char: dict(start=t,nonce=char*48,bound=pre["bound"])
    pre["offer"] = mark(tick,"a")
    request = dict(authority="0"*64,event="offline-only",issue="bc55-"+"0"*24,
                   seal=version,metrics=[11111,123456789,12345],binding=pre["bound"],
                   deadline=pre["t"][0]+600)
    plan = fixture["plan"]
    plan.update(pre)
    plan.update({k:v for k,v in request.items() if k != "binding"})
    plan["script"] = c["sha"](src)
    r = fixture["ready"]
    r.update(boot=boot,issue=plan["issue"],plan=c["sha"](w["pack"](plan)),local=mark(r["t"][1],"b"))
    fixture["raw"] = w["pack"](r).decode()
    def row(at, value):
        now = c["clock"]()
        return dict(start=[100,at-NS,at-NS],end=[101.1,at+NS//10,at+NS//10],
                    sent_boot=now-1_300_000_000,received_boot=now,received_mono=time.monotonic_ns(),result=value)
    exchange = row(r["t"][1],fixture)
    checked = c["checked_ready"](older/"operator.py")
    grant = checked(exchange,request,pre,src)
    first = c["proof"](plan,r,"t",grant["ready"],r["local"])
    stage = previous["stages"]["t"]
    clear = stage["clear"]
    clear["next"] = mark(clear["t"][1],"c")
    answer = dict(inv=r["inv"],start=stage["start"],go=stage["start"]["go"],clear=w["pack"](clear).decode())
    post = row(clear["t"][1],answer)
    second = c["cleared"](post,plan,r)
    scope = dict(BOUND=pre["bound"])
    exec(builder["function"](src.decode(),"ticket"),scope)
    for k,item in zip("tc",(first,second)):
        assert scope["ticket"](plan,r,k,item["proof"],item["mark"]) == item
    reject("bad GO",lambda:c["cleared"](dict(post,result=dict(answer,go="invalid")),plan,r))
    reject("late ready",lambda:checked(dict(exchange,sent_boot=exchange["sent_boot"]-10*NS),request,pre,src))
    reject("late clear",lambda:c["cleared"](dict(post,sent_boot=post["sent_boot"]-5*NS),plan,r))
    reject("receipt reset",lambda:c["upper"](dict(post,sent_boot=c["clock"]()+NS),clear["next"]))
    with tempfile.TemporaryDirectory() as tmp:
        d = Path(tmp)
        def take(item):
            c["spend"](op["save"],d,request,item,lambda:None)
        take(first)
        reject("spent T",lambda:take(first))
        op["save"](d/"grant.json",post)
        reject("wrong proof",lambda:take(dict(second,proof="bad")))
        take(second)
        reject("spent C",lambda:take(second))
    binary = w["encode"](src)
    reject("truncated",lambda:w["unpack"](binary[0][:-4],*binary[1]))
    reject("wrong hash",lambda:w["unpack"](binary[0],len(src),"0"*64))
    frames = {}
    for kind in ("preview","launch","grant","grant_c","status","cancel","smoke","resources"):
        extra = {"launch":dict(preview=pre),"grant":dict(grant,ticket=first),
                 "grant_c":dict(inv=r["inv"],go=answer["go"],ticket=second)}.get(kind,{})
        args = dict(request,op=kind,**extra)
        payload, codec = w["body"](binary,args)
        tree = ast.parse(payload)
        # Inspect the transmitted bytes without executing the payload.
        raw, = [ast.literal_eval(n.value) for n in tree.body
                if isinstance(n,ast.Assign) and getattr(n.targets[0],"id",None) == "raw"]
        assert json.loads(raw) == args and c["sha"](raw) == codec[-1]
        frames[kind] = len(payload)
        compile(payload,"wire","exec")
        def fake(cmd,**kwargs):
            limit = {"resources":78,"smoke":48}.get(kind,21)
            assert kwargs["timeout"] == limit+6 and f"--timeout {limit} " in cmd[-1]
            assert kwargs["input"] == payload
            inner = dict(codec=codec,start=[100,0,0],end=[100.001,10**6,10**6],result={})
            outer = dict(exited=1,exitcode=0,**{"out-data":json.dumps(inner)})
            return SimpleNamespace(returncode=0,stderr=b"",stdout=json.dumps(outer))
        with patch.object(w["subprocess"],"run",fake):
            w["exchange"](["offline --timeout 21 "],binary,args,lambda:None,lambda _:None,lambda _:None)
    w["observed"](exchange)
    reject("gap",lambda:w["observed"](dict(exchange,received_boot=exchange["received_boot"]+3*NS)))
    reject("clock jump",lambda:w["observed"](dict(exchange,end=[123,*exchange["end"][1:]])))
    reject("oversize",lambda:w["body"](binary,dict(pad="x"*3000)))
    # An exception while the SSH client is in flight must not turn into a
    # second dispatch. Let the stub finish and confirm only one submission.
    calls = []
    def lost(*a,**kw):
        calls.append(True)
        raise TimeoutError("lost reply")
    with patch.object(w["subprocess"],"run",lost):
        reject("lost",lambda:w["exchange"](["offline"],binary,dict(op="grant"),lambda:None,lambda _:None,lambda _:None))
    assert len(calls) == 1
    print("wire bytes",frames,"negative cases",len(failures),failures)
    print("verified build, receipts, closed history, T/C exchange, stock outcomes. CPU only")


if __name__ == "__main__":
    main(*map(Path,sys.argv[1:]))
