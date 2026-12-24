# SPDX-License-Identifier: MIT
"""Local PAIR342 B placement evidence only. No transport, issuance or deletion.

Call under the original j lock. A verified delivery83.Plan and a deterministic
calendar classifier belong to the trusted caller. Any exception means reconcile.
"""
import fcntl
import hashlib
import json
import math
import os
import re
import stat
from pathlib import Path

TRACK = "placement354"
DIRS = {".": "root", "worker25": "kit", **{"w25data"+s: "data"+s for s in ("","1","2","3")}}
PREP = {"binding.json", "prepared.json", "controller.py", "release.sha256",
        "stage.inc", "release", "A.json", "link.json"}
STEPS = ("open", "delivered", "run", "calendar", "refused", "inspect",
         "inventory", "dispose", "receipt", "settled")


def need(ok, what):
    if not ok:
        raise ValueError(what)


def wire(x):
    return json.dumps(x, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("ascii")


def sha(b):
    return hashlib.sha256(b).hexdigest()


def digest(x):
    return sha(wire(x))


def raw(path):
    s = path.lstat()
    need(stat.S_ISREG(s.st_mode) and s.st_nlink == 1 and path.resolve(strict=True) == path, "unsafe file")
    data = path.read_bytes()
    t = path.lstat()
    need(os.path.samestat(s,t) and len(data)==s.st_size==t.st_size and s.st_ctime_ns==t.st_ctime_ns, "changed file")
    return data


def get(path):
    def unique(pairs):
        row = dict(pairs)
        need(len(row) == len(pairs), "duplicate key")
        return row
    row = json.loads(raw(path), object_pairs_hook=unique)
    wire(row)
    return row


def names(path):
    need(path.resolve(strict=True) == path and path.is_dir(), "unsafe directory")
    return set(os.listdir(path))


def sync(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def put(path, row):
    data = wire(row)
    with path.open("xb") as out:
        os.fchmod(out.fileno(), 0o600)
        out.write(data)
        out.flush()
        os.fsync(out.fileno())
    sync(path.parent)
    need(raw(path) == data, "record changed")


def uint(n):
    return type(n) is int and 0 <= n < 2**64


def files(path):
    return {k: sha(raw(path/k)) for k in sorted(names(path))}


def exchange(path, name, source):
    intent = get(path/(name+".intent.json"))
    answer = get(path/(name+".json"))
    need(set(intent)=={"epoch","sha256"} and intent["sha256"]==sha(source), "wrong intent")
    need(set(answer)=={"ended","data"} and type(answer["data"]) is dict, "unknown reply")
    times = (intent["epoch"], answer["ended"])
    need(all(type(t) in (float,int) and math.isfinite(t) for t in times)
         and 0 < times[0] <= times[1], "unordered reply")
    return answer["data"]


def original_items(sent, spec, worker_id):
    """delivery83 nine-field metadata -> exact unused retire83 ten-field snapshot."""
    need(len(spec)==30 and set(sent["inventory"])==set(spec), "package set")
    need(sent["spec_sha256"]==digest(spec) and sent["pin"]==spec["SHA256SUMS"][1], "package pin")
    items = {name: sent[key]+[None] for name,key in DIRS.items()}
    for name,(size,h) in spec.items():
        need(re.fullmatch(r"[a-z0-9_]+[.]py|live19_miner|check278|SHA256SUMS",name)
             and uint(size) and size and re.fullmatch("[0-9a-f]{64}",h), "member")
        meta = sent["inventory"][name]
        need(meta[6]==size, "size")
        items["worker25/"+name] = meta+[h]
    dev, parent = sent["parent"]
    need(uint(dev) and uint(parent) and parent, "parent")
    used = {parent}
    for path,row in items.items():
        need(len(row)==10 and all(map(uint,row[:9])) and row[0]==dev
             and row[1]>0 and row[1] not in used, "alias or device")
        used.add(row[1])
        mode = {"worker25/check278":0o100700, "worker25/live19_miner":0o100750}.get(path,0o100640)
        attrs = ([0o40710,0,worker_id,7] if path=="." else [0o40750,0,worker_id,2] if path=="worker25"
                 else [0o40700,worker_id,worker_id,2] if path in DIRS else [mode,0,worker_id,1])
        need(row[2:6]==attrs, "owner, mode or link count")
    return items


def verify_site(row, task, expected, previous):
    """Extended witness from a trusted reader. Never infer absence from log length."""
    dispose = task["phase"]=="dispose"
    extra = {"archived","removed","directories","missing"} if dispose else {"items"}
    keys = {"tag","inventory","total","before","after","locked","released","independent",
            "holders","maps","runners","launches","open_before","open_after","parent"}
    need(type(row) is dict and set(row)==keys|extra and len(wire(row))<800000, "receipt schema")
    need(row["tag"]==digest(task) and row["inventory"]==digest(expected)==task["inventory"]
         and wire(row["parent"])==wire(task["parent"]), "receipt binding")
    need(all(row[k] is True for k in ("locked","released","independent","open_before","open_after")),
         "unverified service or lock")
    need(all(uint(row[k]) and row[k]==0 for k in ("total","holders","maps","runners","launches")),
         "ambiguous worker or holders")
    for step in ("before","after"):
        stamp = row[step]
        need(type(stamp) is list and len(stamp)==4 and all(map(uint,stamp))
             and stamp[0]>previous[0] and stamp[1]==previous[1] and stamp[2]>=previous[2]
             and stamp[3]==previous[3], "stale or changed site")
        previous = stamp
    if dispose:
        need(row["archived"]==task["archived"] and row["missing"] is True
             and uint(row["directories"]) and row["directories"]==len(DIRS)
             and uint(row["removed"]) and row["removed"]==len(expected)-len(DIRS), "incomplete disposal")
    else:
        need(wire(row["items"])==wire(expected), "not exactly the delivered tree")


# Reserve before exposing a one-shot transition. Either file alone blocks replay.
ONCE = {"run","calendar","refused","issuing","inspect","dispose"}


def evidence(steps):
    return ({x+".json" for x in steps} | {x+".once" for x in steps if x in ONCE}
            | {x+".observed" for x in ("inventory","receipt") if x in steps})


def clear_target(parent, owner, prior_ok):
    """Called under j lock for this shared B target only. No implicit success."""
    for name in names(parent):
        if not re.fullmatch(r"b[0-9]+",name) or parent/name==owner:
            continue
        other = parent/name
        need(not other.is_symlink(), "ambiguous B directory")
        if any(os.path.lexists(other/n) for n in (TRACK,"placement","delivery.json")):
            need(prior_ok(other) is True, "shared placement unresolved")



def classify351(cfg, diagnosis, data, check):
    """Adapter for CALENDAR351 shape and the existing pure timer diagnosis."""
    need(data["grant"] is False and all(data[k]==cfg[k] for k in ("boot","instance")), "identity or grant")
    a,b,u,v = (data[k] for k in ("begin","end","lower","upper"))
    need(all(uint(t) and t for t in (a,b,u,v)) and 0<b-a<5_000_000_000 and 0<v-u<5_000_000_000
         and abs(b-a-v+u)<20_000_000, "clock uncertainty")
    th = data["thermal351"]
    need(th["complete"] is th["identity_ok"] is True and th["errors"]==[]
         and uint(th["begin"]) and uint(th["end"]) and b<=th["begin"]<th["end"]<a+5_000_000_000,
         "incomplete measurement")
    calls = ["nvmlInit_v2","nvmlDeviceGetCount_v2"] + 4*[
        "nvmlDeviceGetHandleByIndex_v2","nvmlDeviceGetUUID",
        "nvmlDeviceGetTemperature","nvmlDeviceGetCurrentClocksThrottleReasons"] + ["nvmlShutdown"]
    need(wire(th["codes"])==wire([[k,0] for k in calls]), "NVML")
    before, after = data["first"], data["last"]
    need(all(r["open"] is True and uint(r["read_ns"]) and 0<r["read_ns"]<50_000_000
             and uint(r["at"]) and uint(r["revision"]) and r["revision"]==cfg["revision"]
             and uint(r["unknown"]) for r in (before,after))
         and before["unknown"]==after["unknown"] and 0<before["at"]<a and after["at"]>th["end"], "gateway")
    cards = th["cards"]
    need(type(cards) is list and len(cards)==4 and all(
        uint(c["index"]) and c["index"]==i and c["bound"] is True and uint(c["celsius"]) and c["celsius"]>0
        and uint(c["thermal"]) and c["thermal"] in (0,32,64,96) for i,c in enumerate(cards)), "card")
    passed = all(c["celsius"]<=90 and c["thermal"]==0 for c in cards)
    need(th["stock_ok"] is passed, "stock disagreement")
    hits = diagnosis(data["rows"],(v+999)//1000)
    need(type(hits) is list and (check is None or wire(hits)==wire(check["conflicts"])), "timer evidence")
    if not passed:
        return "stock"
    need(check is not None, "missing calendar-check")
    return "timers" if hits else "pass"


class Placement:
    def __init__(self, folder, j, ledger, operator, plan, calendar, classify, guard, prior_ok,
                 *, target, worker_id):
        # Deployment constants must come from the trusted build, never a reply.
        need(type(target) is str and target and uint(worker_id) and worker_id, "missing build constants")
        self.target, self.worker_id = target, worker_id
        self.f, self.j, self.ledger, self.operator = map(Path,(folder,j,ledger,operator))
        self.q = self.f/TRACK
        self.plan, self.calendar, self.classify = plan, calendar, classify
        self.guard, self.prior_ok = guard, prior_ok

    def _guard(self, fd):
        need(__debug__ and self.f.is_relative_to(self.j) and self.j.resolve(strict=True)==self.j
             and os.path.samestat(os.fstat(fd),self.j.stat()), "operator lock")
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        need(self.guard(self.f) is True, "stop, authority or pair")
        clear_target(self.f.parent,self.f,self.prior_ok)
        for d in (self.j,self.f.parent,self.f,self.f/"issue",self.q):
            need(not any(os.path.lexists(d/n) for n in ("STOP","CANCEL","REVOKE","cancel-request.json")), "stop")

    def _base(self, live):
        f, plan = self.f, self.plan
        b = get(f/"binding.json")
        gen, op = b["generation"], b["operation"]
        need(re.fullmatch("b[0-9]+",f.name) and re.fullmatch("[0-9a-f]{32}",gen) and int(gen,16)
             and op=="S26-"+f.name.upper()+"-"+gen[:12] and b["leg"]=="B"
             and wire(b["ranks"])==b"[0,1,2,3]" and b["gpu0"] is True, "not bound B")
        bh = sha(raw(f/"binding.json"))
        prep = get(f/"prepared.json")
        need(prep["binding"]==bh and prep["preparation_only"] is True and prep["leg"]=="B"
             and b["version"]==sha(raw(f/"release.sha256")) and b["stage"]==sha(raw(f/"stage.inc")),
             "build changed")
        logs = raw(self.ledger)
        need(logs.endswith(b"\n") and op.encode() not in logs and gen.encode() not in logs
             and bh.encode() not in logs, "ledger effect")
        if live:
            need(sha(logs)==b["prior_ledger"] and sha(raw(self.operator))==b["prior_operator"], "prior changed")
            need(not os.path.lexists(self.j/"gpu0-inflight.json"), "busy slot")
        need(not os.path.lexists(self.j/("spent-"+op+".json")), "spent")
        need(type(self.calendar) is bytes and self.calendar and uint(plan.count) and plan.count>0, "source")
        return dict(operation=op,generation=gen,binding=bh,version=b["version"],root=self.target,
                    source=sha(self.calendar),parts=plan.count,first=sha(plan.source([]).encode()),
                    spec=digest(plan.spec),site=digest(plan.cfg),ledger=b["prior_ledger"],
                    prepared={n:sha(raw(f/n)) for n in PREP-{"release"}},release=files(f/"release"))

    def _delivery(self, base):
        path, plan = self.f/"placement", self.plan
        need(names(path)=={f"part{i}"+s for i in range(plan.count)
                           for s in (".inc",".intent.json",".json")}, "partial or uncertain delivery")
        rows = []
        for i in range(plan.count):
            part = f"part{i}"
            source = raw(path/(part+".inc"))
            need(source==plan.source(rows).encode(), "source changed")
            rows.append(exchange(path,part,source))
        sent = plan.finish(rows)
        delivery = get(self.f/"delivery.json")
        need(delivery["ok"] is True and delivery["generation"]==base["generation"]
             and delivery["version"]==base["version"] and wire(delivery["receipt"])==wire(sent)==wire(rows[-1]),
             "incomplete delivery")
        need(all(sent[k]==base[k] for k in ("operation","binding","generation","parts","site"))
             and sent["end"]==sent["total"] and sent["prefix"]==sent["xz"]
             and sent["index"]+1==plan.count, "wrong final part")
        return dict(parts=files(path),delivery=sha(raw(self.f/"delivery.json"))), sent

    def _decision(self, base):
        path = self.f/"issue"
        present = names(path)
        keys = {"calendar.intent.json","calendar.json"}
        need(present==keys or present==keys|{"calendar-check.json"}, "uncertain calendar or launch")
        data = exchange(path,"calendar",self.calendar)
        check = get(path/"calendar-check.json") if "calendar-check.json" in present else None
        if "calendar-check.json" in present:
            need(type(check) is dict, "malformed calendar check")
            need(check["program"]==base["operation"] and uint(check["stamp"]) and check["stamp"], "calendar program")
        reason = self.classify(data,check)
        need(reason in ("stock","timers","pass"), "unknown outcome")
        need(uint(data["last"]["at"]) and uint(data["first"]["at"])
             and data["last"]["at"]>data["first"]["at"], "missing clock witness")
        return dict(reason=reason,files=files(path),first=data["first"]["at"],last=data["last"]["at"])

    def _record(self, step, live):
        """Recompute all predecessors from evidence, never trust a success bit."""
        path = self.f
        index = 4 if step=="issuing" else STEPS.index(step)
        required = PREP | {TRACK}
        if index>=1:
            required |= {"placement","delivery.json"}
        interval = {}
        if index>=3:
            required.add("issue")
            if any(n.startswith("interval281") for n in names(path)):
                group = {"interval281"+s for s in (".inc",".intent.json",".json")}
                required |= group
                interval = {n:sha(raw(path/n)) for n in group}
                exchange(path,"interval281",raw(path/"interval281.inc"))
        need(names(path)==required, "competing, partial or unknown effect")
        base = self._base(live)
        if index>=1:
            delivery, sent = self._delivery(base)
        if index==3:
            need(not names(path/"issue"), "calendar already attempted")
        if index>=4:
            decision = self._decision(base)
            need(decision["first"]>sent["after"][0], "calendar predates delivery")
            need((decision["reason"]=="pass")==(step=="issuing"), "wrong branch")
        if index>=5:
            expected = original_items(sent,self.plan.spec,self.worker_id)
            anchor = [decision["last"], *sent["after"][1:4]]
            archive = digest({n:v[9] for n,v in expected.items() if n not in DIRS})
        previous = None
        for phase in (*STEPS[:index],step):
            item = dict(phase=phase,previous=previous)
            if phase=="open":
                item.update(base)
            elif phase=="delivered":
                item.update(delivery)
            elif phase=="calendar":
                item.update(interval=interval,source=base["source"])
            elif phase in ("refused","issuing"):
                item.update(decision)
            elif phase in ("inspect","dispose"):
                item.update(binding=base["binding"],root=self.target,parent=sent["parent"],site=sent["site"],
                            inventory=digest(expected),anchor=anchor)
                if phase=="dispose":
                    item.update(archived=archive)
                task = item
            elif phase in ("inventory","receipt"):
                row = get(self.q/(phase+".observed"))
                verify_site(row,task,expected,anchor)
                anchor = row["after"]
                item.update(witness=sha(raw(self.q/(phase+".observed"))))
            elif phase=="settled":
                item.update(operation=base["operation"],binding=base["binding"],inventory=digest(expected),
                            archived=archive,refusal=sha(raw(self.q/"refused.json")),
                            receipt=sha(raw(self.q/"receipt.json")))
            if phase!=step:
                need(raw(self.q/(phase+".json"))==wire(item), "evidence changed at "+phase)
                if phase in ONCE:
                    need(get(self.q/(phase+".once"))==digest(item), "lost reservation")
            previous = digest(item)
        return item

    def advance(self, fd, step, reply=None):
        """One transition. Never call again after an error or uncertain outcome."""
        self._guard(fd)
        index = 4 if step=="issuing" else STEPS.index(step)
        need((reply is not None)==(step in ("inventory","receipt")), "wrong witness")
        if step=="open":
            need(names(self.f)==PREP, "existing or ambiguous B")
            self.q.mkdir(mode=0o700)
            sync(self.f)
        need(names(self.q)==evidence(STEPS[:index]), "not the unique next transition")
        if reply is not None:
            put(self.q/(step+".observed"),reply)
        record = self._record(step,True)
        self._guard(fd)
        b = get(self.f/"binding.json")
        need(sha(raw(self.ledger))==b["prior_ledger"] and sha(raw(self.operator))==b["prior_operator"]
             and not any(os.path.lexists(self.f/n) for n in ("intent.json","issued.json","window.json"))
             and not os.path.lexists(self.j/"gpu0-inflight.json")
             and not os.path.lexists(self.j/("spent-"+b["operation"]+".json")), "concurrent effect")
        if step in ONCE:
            put(self.q/(step+".once"),digest(record))
        put(self.q/(step+".json"),record)
        return record

    def settled(self):
        """Historical check only. Never grants a run or invokes a transport."""
        need(names(self.q)==evidence(STEPS), "unresolved placement")
        need(wire(self._record("settled",False))==raw(self.q/"settled.json"), "bad settlement")
        return True
