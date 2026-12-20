"""Sol's one-shot LOCAL13 controller. Importing this module never opens an exchange."""
import argparse
import ast
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import runpy
import sys
import time
from types import SimpleNamespace

NS = 10**9
HERE = Path(__file__).resolve().parent
REPLY = "SOL-ASTRA-NEURO-LOCAL13-20261221-R1-PAIR6-READY1"
OP = "4548961c32115d2250226919723131007f6c1503a316fcfef2733cce69954940"
PAST = "d2eca040f3e1a3ba6f9992ca69335204292b641a52a9277b8a0def4cbe4b896d"


def sha(data):
    return hashlib.sha256(data).hexdigest()


def read(path, pin=None):
    assert path.is_file() and path.resolve(strict=True) == path
    raw = path.read_bytes()
    if pin:
        assert sha(raw) == pin, "changed input"
    return raw


def clock():
    return time.clock_gettime_ns(time.CLOCK_BOOTTIME)


def checked_ready(operator):
    # The first age is original. Replace only the second, cross-host Unix
    # estimate with a conservative local interval measured from before send.
    src = operator.read_text()
    assert sha(src.encode()) == OP
    node, = [f for f in ast.parse(src).body if getattr(f,"name",None) == "checked_ready"]
    body = ast.get_source_segment(src, node)
    prior = "0<=time.time()-r['t'][0]-x['bounds'][0]<9"
    assert body.count(prior) == 1
    scope = dict(time=time, NS=NS, re=re, json=json, sha=sha, upper=upper,
                 pack=lambda x: json.dumps(x,separators=(",",":"),allow_nan=False).encode())
    exec(body.replace(prior, "upper(x,r['local'])<9*NS"),scope)
    return scope["checked_ready"]


def upper(row, mark):
    start, end = row["start"][2], row["end"][2]
    assert start <= mark["start"] <= end
    # Attribute all round-trip overhead to the return leg. Never refresh
    # the budget on receipt. Include margin for oscillator and read skew.
    elapsed = clock() - row["sent_boot"]
    assert 0 < elapsed < 25*NS
    result = elapsed - (mark["start"]-start) + 100_000_000
    assert result >= 0
    return result


def proof(plan, ready, stage, receipt, mark):
    assert stage in ("t","c") and mark["bound"] == plan["bound"]
    assert re.fullmatch("[a-f0-9]{48}",mark["nonce"])
    return dict(role="sol",stage=stage,issue=plan["issue"],authority=plan["authority"],
                event=plan["event"],script=plan["script"],seal=plan["seal"],boot=plan["boot"],
                gen=plan["gen"],inv=ready["inv"],plan=ready["plan"],device=plan["device"],
                bound=plan["bound"],proof=receipt,mark=mark)


def cleared(row, plan, ready):
    v = row["result"]
    rec = json.loads(v["clear"])
    a = v["start"]
    assert v["inv"] == ready["inv"] and re.fullmatch("[0-9a-f]{64}",v["go"])
    assert a["mode"] == "t" and a["go"] == v["go"] and a["t"] == rec["start"]
    assert ready["t"][1] < a["t"][1] < rec["end"][1] <= rec["t"][1] < a["t"][1]+7_500_000_000
    assert rec["rc"] == 0 and rec["err"] == sha(b"") and rec["observed"] > 1
    assert all(type(rec[k]) is int and rec[k] > 0 for k in ("pid","ppid","birth","parent_birth"))
    assert re.fullmatch("[a-f0-9]{64}",rec["out"])
    assert rec["next"]["nonce"] != ready["local"]["nonce"] and upper(row,rec["next"]) < 5*NS
    return proof(plan, ready, "c", sha(v["clear"].encode()), rec["next"])


def spend(save, folder, request, ticket, check):
    stage = ticket["stage"]
    assert stage in ("t","c") and ticket["role"] == "sol"
    assert all(ticket[k] == request[k] for k in ("seal","authority","event","issue"))
    assert ticket["bound"] == request["binding"]
    if stage == "c":
        first = json.loads(read(folder/"spent-t.json"))["ticket"]
        assert first["stage"] == "t" and ticket["mark"]["nonce"] != first["mark"]["nonce"]
        assert all(first[k] == ticket[k] for k in ticket.keys()-{"proof","mark","stage"})
        answer = json.loads(read(folder/"grant.json"))["result"]
        assert sha(answer["clear"].encode()) == ticket["proof"]
    check()
    # Original save uses xb + fsync on file and parent. A crash here loses
    # the remaining opportunity, never makes the ticket reusable.
    save(folder/f"spent-{stage}.json",dict(t=clock(),ticket=ticket))
    assert json.loads(read(folder/f"spent-{stage}.json"))["ticket"] == ticket
    check()


def returned(status):
    tags = status["tags"]
    if (status["unit"] != "inactive" or status["hold"] is not False or
            status["engine"] != "ready" or status["miner"] != "running" or
            "post" not in tags or {"pending","post-failure"} & tags.keys()):
        return "unconfirmed"
    if "hold" not in tags:
        return "no-hold"
    if "unchanged" in tags and "release" not in tags:
        return "unchanged"
    if not {"restored","reply","release"} <= tags.keys():
        return "unconfirmed"
    held, stock = tags["hold"], tags["restored"]
    assert stock["inv"] == held["inv"] == tags["post"]["inv"] == tags["release"]["inv"]
    assert stock["pid"] != held["pid"] and stock["gen"] > held["gen"] and stock["kv"] == 3719907
    assert tags["post"]["t"][1] <= tags["release"]["t"][1] <= stock["t"][1] < tags["post"]["t"][1]+145*NS
    return "stock"


def admission_pins(pins):
    current = {
        "sol-link-native-reconnect.py":"ea7a3b667d7dcb6f78d7360a4704df5b05f57b9279a25f09b71af2473893fa6e",
        "sol-link-native-control.py":"a8fbd159f118acbb9065014ae1fad0a2ad99e4bea2ef1515e790357c21f86068",
        "friday-kimi-peer-wake.py":"4822d3cbd374149166db0bb0c946c5a409d7deedad74ef227616ee0515525195",
        "friday_kimi_peer.py":"104129cc9eeb5c0aa1323c783a675868836819d3e8975543e032827f283ebca1",
        "AGENTS.md":"d9bfa1d284bc9e5214cc75defbdf198417e78d993d95ee93b214f7dce3b9dd8c"}
    for name,pin in pins.items():
        path = Path(name)
        read(path,current.get(path.name,pin))


def run(root, team, tree, event, version):
    assert __debug__ and sys.flags.isolated and sys.flags.dont_write_bytecode and not sys.flags.no_site
    assert re.fullmatch("[a-f0-9]{64}",version)
    assert re.fullmatch("ASTRA-SOL-NEURO-LOCAL13-20261221-R1-[A-Z0-9-]+",event)
    os.umask(0o077)
    private = root/"authority64/local13/pair6"
    assert HERE == private/"bundle" and HERE.resolve() == HERE
    folder = private/"issue"
    origin = clock()
    ref = time.time()-time.monotonic()
    epoch = origin-time.monotonic_ns()
    manifest = json.loads(read(HERE/"manifest.json",version))
    assert manifest["schema"] == "local13-pair6-v1" and manifest["operator"] == OP
    def verify():
        read(HERE/"manifest.json",version)
        read(private/"binding.json",manifest["inputs"])
        for name,pin in manifest["files"].items():
            read(HERE/name,pin)
        read(team/"bin/friday_kimi_peer.py","104129cc9eeb5c0aa1323c783a675868836819d3e8975543e032827f283ebca1")
        read(root/"tcpack14/operator.py",OP)
        read(root/"tcpack14/notice.py","0a6e85605a1960342abf4babbac5720d3183d8fb8aad0aa595bed2544a56919f")
        read(root/"notice/reconcile.py","74aa31e0571b682385b224f7d2103bcba4d80823b5f23e7a343a869d7a96164d")
        read(team.parents[1]/"runtime/friday-kimi-peer-wake.py","4822d3cbd374149166db0bb0c946c5a409d7deedad74ef227616ee0515525195")
    verify()
    load = lambda name: runpy.run_path(str(HERE/name))
    op = runpy.run_path(str(root/"tcpack14/operator.py"))
    admission_pins(op["ADMISSION_PINS"])
    gate = load("authority.py")["make_guard"](team,tree,event,version,REPLY)
    native = runpy.run_path(str(root/"tcpack14/notice.py"))["validate"]
    wire = load("wire.py")
    approval = read(team/"messages"/(event+".json"))
    auth = sha(approval)
    ticket_event = json.loads(approval)
    assert json.loads(read(team/"queues/sol/inbox"/(event+".json")))["message"]["sha256"] == auth
    a = SimpleNamespace(event=event,deadline=time.time()+300)
    op["history_scope"](event,auth)
    op["rates_module"]()
    check_ready = checked_ready(root/"tcpack14/operator.py")
    src = read(HERE/"guest.py")
    prepared, cmd = wire["encode"](src), wire["connection"](root)
    save = op["save"]
    def guard():
        gate()
        assert not any(os.path.lexists(p) for p in (private/"CANCEL",folder/"cancel-request.json"))
        assert 0 <= clock()-origin < 300*NS and abs(clock()-time.monotonic_ns()-epoch) < 20_000_000
        assert abs(time.time()-time.monotonic()-ref) < .1
    def live():
        guard()
        verify()
        admission_pins(op["ADMISSION_PINS"])
        op["history_scope"](event,auth)
        native(a,ticket_event,auth)
        guard()
    live()
    lock = os.open(private,os.O_DIRECTORY|os.O_RDONLY)
    fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    folder.mkdir(mode=0o700)
    os.fsync(lock)
    request = dict(event=event,seal=version,authority=auth,issue="bc55-"+auth[:24],binding=manifest["binding"])
    save(folder/"intent.json",dict(request=request,origin=origin,native=a.native))
    request["metrics"] = load("preflight.py")["preflight"](root,folder,manifest["boot"],guard)
    live()
    save(folder/"request.json",request)
    def exchange(name, edge=lambda _:None, **extra):
        recovery = name in ("cancel","status","resources")
        target = name if name != "status" else "status-"+str(clock())
        def send_at(before):
            if not recovery:
                guard()
            edge(before)
        last = clock()
        def monitor():
            nonlocal last
            if recovery:
                return
            guard()
            if name in ("launch","grant","grant_c") and clock()-last >= NS:
                live()
                last = clock()
        return wire["exchange"](cmd,prepared,dict(request,op=name,**extra),
                                monitor,
                                lambda v:save(folder/(target+".json"),v),send_at)
    pre_row = exchange("preview")
    pre = pre_row["result"]
    assert pre["history"]["identity"] == PAST and pre["offer"]["bound"] == pre["bound"] == request["binding"]
    assert pre["boot"] == manifest["boot"] and pre["device"] == json.loads(read(private/"binding.json"))["data"]["binding"]["board"]["devices"][0]
    request["deadline"] = pre["t"][0] + 600
    op["history_scope"](event,auth)
    live()
    def before_launch(_):
        assert upper(pre_row,pre["offer"]) < 5*NS
        assert clock()-origin < 115*NS
    before_launch(0)
    started = clock()
    save(folder/"attempt.json",dict(boot=started,preview=sha(read(folder/"preview.json"))))
    def cancel():
        if os.path.lexists(folder/"cancel-request.json"):
            return
        save(folder/"cancel-request.json",dict(t=clock()))
        try:
            exchange("cancel")
        except Exception:
            print("cancel unconfirmed, read back only",flush=True)
    issued = False
    interrupted = False
    try:
        x = exchange("launch",before_launch,preview=pre)
        x["received_mono"] = time.monotonic_ns()
        launch = x["result"]
        plan,r = launch["plan"],launch["ready"]
        auth_t = check_ready(x,request,pre,src)
        first = proof(plan,r,"t",auth_t["ready"],r["local"])
        live()
        spend(save,folder,request,first,guard)
        def before_t(_):
            assert auth_t == check_ready(x,request,pre,src)
        granted = exchange("grant",before_t,ticket=first,**auth_t)
        second = cleared(granted,plan,r)
        live()
        spend(save,folder,request,second,guard)
        def before_c(_):
            assert second == cleared(granted,plan,r)
        result = exchange("grant_c",before_c,inv=r["inv"],go=granted["result"]["go"],ticket=second)
        assert result["result"]["ticket"] == second and result["result"]["inv"] == r["inv"]
        issued = True
    except BaseException as exc:
        interrupted = True
        print("exchange stopped",type(exc).__name__,flush=True)
        cancel()
    stop_at = started + 210*NS
    while clock() < stop_at:
        if issued:
            try:
                live()
            except BaseException:
                issued = False
                cancel()
        try:
            status = exchange("status")["result"]
        except Exception:
            cancel()
            raise RuntimeError("observation lost, verify effect without replay")
        if status["unit"] == "inactive":
            # A cancel can arrive before launch has published the intent.
            # An empty early status cannot close that outstanding exchange.
            if "post" in status["tags"] or not interrupted or clock()-started >= 32*NS:
                break
        time.sleep(1)
    else:
        raise RuntimeError("return not verified")
    state = returned(status)
    print("readback",state,sorted(status["tags"]),flush=True)
    assert state != "unconfirmed", "independent recovery requires readback"
    smoke_ok = False
    if state == "stock" and not status["busy"] and issued and clock()-started < 210*NS and clock()-origin < 240*NS:
        try:
            live()
            save(folder/"smoke-intent.json",dict(t=clock()))
            test = exchange("smoke")["result"]
            smoke_ok = test["ok"] is True and test["http_status"] == 200
        except Exception:
            print("smoke unconfirmed, read back resources only",flush=True)
    # New demand can defer stock or the post-check. Do not mask a partial
    # return or treat a failed exchange as permission to submit it again.
    resources = exchange("resources")["result"]
    assert resources["ready"] and resources["gpu_count"] == 4 and clock()-started < 300*NS
    assert state == "stock" and issued and smoke_ok
    tags = status["tags"]
    assert tags["go"]["ticket"] == first and tags["cgrant"]["ticket"] == second
    assert tags["cgrant"]["go"] == tags["granted"]["go_sha"] == granted["result"]["go"]
    assert status["archive"]["cgrant"] == result["result"]["grant"]
    assert status["stages"]["t"]["clear"] == json.loads(granted["result"]["clear"])
    save(folder/"result.json",op["report"](status,folder))
    print("verified T-C and return",flush=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("root","team","tree"):
        p.add_argument("--"+name,required=True,type=Path)
    p.add_argument("--acceptance",required=True)
    p.add_argument("--version",required=True)
    p.add_argument("--confirmed",required=True,choices=["Sol-owner-current-idle-open-no-conflict"])
    args = p.parse_args()
    run(args.root,args.team,args.tree,args.acceptance,args.version)
