# SPDX-License-Identifier: MIT
"""Run with python3 -IBS test_unissued354.py. Only fresh local disposable fixtures."""
import functools
import os
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
import unissued354 as u

H, D = u.sha, u.digest
need = u.need
SEED = b"synthetic"
GEN = "d"*32
CAL = b"synthetic calendar"
BLOCK = 600000


def metadata(ino,mode,uid,gid,links,size=64):
    return [2,ino,mode,uid,gid,links,size,1000,1001]


class FakePlan:
    """Independent imitation, no delivery source, operator or package is executed."""
    def __init__(self,op,bh):
        self.cfg = dict(boot=H(b"boot"),instance=H(b"test"),miner=12,runtime=3,
                        revision=7,PROXY=123,APPGEN="c"*32)
        self.spec = {n:[64,H(n.encode())] for n in
                     ("live19_miner","check278","SHA256SUMS",*[f"item{i}.py" for i in range(27)])}
        self.count = 2
        self.payload = b"X"*BLOCK+b"Y"
        self.base = dict(operation=op,generation=GEN,binding=bh,parts=2,total=BLOCK+1,site=D(self.cfg),
            plan=H(b"fake"),start_miner=12,spec_sha256=D(self.spec),pin=self.spec["SHA256SUMS"][1],
            xz=H(self.payload),raw=H(b"raw"))
        self.rows = []
        for i in range(2):
            end = min((i+1)*BLOCK,len(self.payload))
            row = dict(self.base,index=i,offset=BLOCK*i,end=end,chunk=H(self.payload[i*BLOCK:end]),
                       prefix=H(self.payload[:end]),previous=D(self.rows[-1]) if i else None,
                       before=[10*i+1,7,12,3,True,False,0,0],after=[10*i+2,7,12,3,True,False,0,0],
                       parent=[2,10],tmp=metadata(11,0o100600,0,0,1,end),root=metadata(12,0o40700,0,0,2))
            if i:
                row.update(root=metadata(12,0o40710,0,10240,7),kit=metadata(13,0o40750,0,10240,2),
                           inventory={})
                for k,s in enumerate(("","1","2","3")):
                    row["data"+s] = metadata(14+k,0o40700,10240,10240,2)
                for k,name in enumerate(self.spec):
                    mode = {"check278":0o100700,"live19_miner":0o100750}.get(name,0o100640)
                    row["inventory"][name] = metadata(20+k,mode,0,10240,1)
            self.rows.append(row)

    def source(self, rows):
        need(u.wire(rows)==u.wire(self.rows[:len(rows)]), "bad prefix")
        return "mock:"+D(self.rows[len(rows)])

    def finish(self, rows):
        need(u.wire(rows)==u.wire(self.rows), "bad final receipt or chain")
        return rows[-1]


def diagnosis(rows, now):
    need(now==112 and rows in ([{"hit":False}],[{"hit":True}]), "bad timer clock")
    return [{"unit":"mock.timer"}] if rows[0]["hit"] else []


def observation(cfg, reason):
    calls = ["nvmlInit_v2","nvmlDeviceGetCount_v2"]+4*["nvmlDeviceGetHandleByIndex_v2","nvmlDeviceGetUUID",
            "nvmlDeviceGetTemperature","nvmlDeviceGetCurrentClocksThrottleReasons"]+["nvmlShutdown"]
    cards = [dict(index=i,bound=True,celsius=90,thermal=0) for i in range(4)]
    if reason=="hot":
        cards[1]["celsius"] = 91
    if reason=="bits":
        cards[2]["thermal"] = 32
    return dict(grant=False,boot=cfg["boot"],instance=cfg["instance"],begin=50000,end=61000,
                lower=100001,upper=111001,rows=[dict(hit=reason=="timers")],
                first=dict(at=49999,open=True,read_ns=123,revision=7,unknown=0),
                last=dict(at=70005,open=True,read_ns=123,revision=7,unknown=0),
                thermal351=dict(complete=True,identity_ok=True,cards=cards,codes=[[x,0] for x in calls],
                                begin=61010,end=70000,errors=[],stock_ok=reason not in ("hot","bits")))


def store(path,x):
    path.write_bytes(u.wire(x))


def mock_call(parent,name,code,row):
    store(parent/(name+".intent.json"),dict(epoch=21,sha256=H(code)))
    store(parent/(name+".json"),dict(ended=22,data=row))


def alter(path,fn):
    obj = u.get(path)
    fn(obj)
    store(path,obj)


def denied(fn):
    try:
        fn()
    except (ValueError,OSError,KeyError,TypeError):
        return
    raise AssertionError("unexpected acceptance")


class Case:
    def __init__(self,root,reason):
        self.j = root/"local"
        self.f = self.j/"live"/"series"/"b900"
        self.f.mkdir(parents=True)
        self.ledger = root/"ledger.jsonl"
        self.op = root/"OPERATOR.md"
        self.ledger.write_bytes(b'{"example":1}\n')
        self.op.write_bytes(SEED)
        self.fd = os.open(self.j,os.O_RDONLY|os.O_DIRECTORY)
        self.valid = True
        self.reason = reason
        self.operation = "S26-B900-"+GEN[:12]
        self.q = self.f/u.TRACK
        self.parts, self.issue = self.f/"placement", self.f/"issue"
        self.spent = self.j/("spent-"+self.operation+".json")
        self.slot = self.j/"gpu0-inflight.json"
        for key in ("controller.py","stage.inc","release.sha256","link.json","A.json"):
            (self.f/key).write_bytes(SEED)
        (self.f/"release").mkdir()
        (self.f/"release"/"worker25.py").write_bytes(SEED)
        binding = dict(leg="B",ranks=[0,1,2,3],gpu0=True,generation=GEN,operation=self.operation,
                       prior_ledger=H(self.ledger.read_bytes()),prior_operator=H(SEED),
                       version=H(SEED),stage=H(SEED))
        store(self.f/"binding.json",binding)
        store(self.f/"prepared.json",dict(binding=D(binding),leg="B",preparation_only=True))
        self.plan = FakePlan(self.operation,D(binding))
        classify = functools.partial(u.classify351,self.plan.cfg,diagnosis)
        self.p = u.Placement(self.f,self.j,self.ledger,self.op,self.plan,CAL,classify,
                             lambda f:self.valid and f==self.f,lambda _:False, target="synthetic", worker_id=10240)
        self.tasks = {}

    def witness(self,dispose):
        sent = self.plan.rows[-1]
        items = {".":sent["root"]+[None],"worker25":sent["kit"]+[None]}
        for k in ("data","data1","data2","data3"):
            items["w25"+k] = sent[k]+[None]
        hashes = {}
        for n,meta in sent["inventory"].items():
            hashes["worker25/"+n] = self.plan.spec[n][1]
            items["worker25/"+n] = meta+[self.plan.spec[n][1]]
        t = 90000 if dispose else 80000
        task = self.tasks["dispose" if dispose else "inspect"]
        row = dict(tag=D(task),parent=[2,10],inventory=D(items),independent=True,locked=True,released=True,
                   before=[t,7,12,3],after=[t+10,7,12,3],open_before=True,open_after=True,total=0,
                   holders=0,maps=0,runners=0,launches=0)
        if dispose:
            row.update(removed=30,directories=6,missing=True,archived=D(hashes))
        else:
            row["items"] = items
        return row

    def next(self,step):
        self.tasks[step] = self.p.advance(self.fd,step,self.reply)

    def prepare(self,step):
        self.reply = None
        if step=="delivered":
            self.parts.mkdir()
            rows = self.plan.rows
            for i,row in enumerate(rows):
                code = self.plan.source(rows[:i]).encode()
                (self.parts/f"part{i}.inc").write_bytes(code)
                mock_call(self.parts,f"part{i}",code,row)
            store(self.f/"delivery.json",dict(ok=True,receipt=rows[-1],generation=GEN,version=H(SEED),msk="test"))
        elif step=="calendar":
            self.issue.mkdir()
            if self.reason=="bits":
                (self.f/"interval281.inc").write_bytes(SEED)
                mock_call(self.f,"interval281",SEED,{"interval_only":True})
        elif step in ("refused","issuing"):
            data = observation(self.plan.cfg,self.reason)
            mock_call(self.issue,"calendar",CAL,data)
            if self.reason!="bits":
                store(self.issue/"calendar-check.json",dict(program=self.operation,stamp=124,
                     conflicts=diagnosis(data["rows"],112)))
        elif step in ("inventory","receipt"):
            self.reply = self.witness(step=="receipt")


def scenario(stop=None, mutate=None, reason="hot"):
    with tempfile.TemporaryDirectory(prefix=".fixture-") as tmp:
        c = Case(Path(tmp),reason)
        try:
            phases = (*u.STEPS[:4],"issuing") if reason=="pass" else u.STEPS
            for step in phases:
                c.prepare(step)
                if step==stop:
                    mutate(c)
                    denied(lambda:c.next(step))
                    need(not (c.q/"settled.json").exists(), "unexpected closure")
                    return
                c.next(step)
                if step in ("open","run","calendar","inspect","dispose","settled"):
                    denied(lambda:c.next(step))
            need(stop is None,"test phase not reached")
            need(c.op.read_bytes()==SEED and c.ledger.read_bytes()==b'{"example":1}\n',"unauthorized write")
            need(u.get(c.issue/"calendar.json")["data"]==observation(c.plan.cfg,reason),"changed sample")
            need(not (c.f/"launched.json").exists(), "unexpected launch")
            if reason=="pass":
                need((c.q/"issuing.json").exists() and not (c.q/"refused.json").exists(),"wrong branch")
                denied(lambda:c.next("refused"))
            else:
                need(c.p.settled(),"settlement")
                need(c.tasks["refused"]["reason"]==("timers" if reason=="timers" else "stock"),"refusal")
                c.ledger.write_bytes(c.ledger.read_bytes()+b'{"unrelated":1}\n')
                c.op.write_bytes(b"later operator")
                need(c.p.settled(),"history after other operations")
                (c.q/"receipt.observed").write_bytes(b"{}")
                denied(c.p.settled)
            need(not any(t.exists() for t in (c.spent,c.slot)) and not (c.f/"worker-retire").exists(),
                 "slot or return appeared")
            need(not any((c.f/n).exists() for n in ("issued.json","intent.json","closed.json","returned.json")),
                 "synthetic issuance")
        finally:
            os.close(c.fd)


def bad_tree(c,key):
    tree = c.reply["items"]
    if key=="empty-log":
        tree["w25data/test.ledger"] = metadata(71,0o100600,10240,10240,1,0)+[H(b"")]
    elif key=="rank":
        tree["0"] = metadata(71,0o40700,0,0,2)+[None]
    elif key=="lost":
        del tree["worker25/item1.py"]
    elif key=="digest":
        tree["worker25/item1.py"][-1] = H(b"wrong")
    else:
        tree["w25data"][int(key)] += 1
    c.reply["inventory"] = D(tree)


def bad_calendar(c,fn):
    alter(c.issue/"calendar.json",lambda a:fn(a["data"]))


def reject_with_bad_witness(c):
    bad = dict(c.reply,holders=1)
    denied(lambda:c.p.advance(c.fd,"inventory",bad))
    need((c.q/"inventory.observed").exists(),"lost invalid witness")


def lost_record(c,step):
    (c.q/(step+".json")).unlink()
    denied(lambda:c.p.advance(c.fd,step))
    need(not (c.q/(step+".json")).exists(),"recreated lost record")


def change_during_check(c):
    checks = []
    def guard(folder):
        checks.append(folder)
        if len(checks)==2:
            (folder/"intent.json").touch()
        return True
    c.p.guard = guard


def run():
    passed = []
    for reason in ("hot","bits","timers","pass"):
        scenario(reason=reason)
        passed.append(reason)
    def test(name, step, mutate, reason="hot"):
        scenario(step,mutate,reason)
        passed.append(name)
    test("stop","open",lambda c:setattr(c,"valid",False))
    test("claimed-grant","refused",lambda c:bad_calendar(c,lambda d:d.update(grant=True)))
    test("calendar-before-delivery","refused",lambda c:bad_calendar(c,lambda d:d["first"].update(at=11)))
    test("inspection-before-rejection","inventory",lambda c:c.reply.update(before=[70004,7,12,3]))
    test("legacy-placement","open",lambda c:(c.f.parent/"b901"/"placement").mkdir(parents=True))
    test("legacy-delivery","open",lambda c:(c.f.parent/"b901"/"delivery.json").mkdir(parents=True))
    test("lost-run-no-replay","calendar",lambda c:lost_record(c,"run"))
    test("lost-inspect-no-replay","inventory",lambda c:lost_record(c,"inspect"))
    test("lost-dispose-no-replay","receipt",lambda c:lost_record(c,"dispose"))
    test("lost-reservation","receipt",lambda c:(c.q/"dispose.once").unlink())
    test("intent-in-final-guard","dispose",change_during_check)
    test("intent-before-issued","issuing",lambda c:(c.f/"intent.json").touch(),"pass")
    test("wrong-guard-on-pass","issuing",lambda c:setattr(c,"valid",False),"pass")
    test("target-busy","open",lambda c:(c.f.parent/"b901"/u.TRACK).mkdir(parents=True))
    test("stale-mark","open",lambda c:c.q.mkdir())
    test("unknown-part","delivered",lambda c:(c.parts/"part0.json").unlink())
    test("extra-part","delivered",lambda c:(c.parts/"part2.inc").touch())
    test("error-part","delivered",lambda c:(c.parts/"part1.error.json").touch())
    test("part-source","delivered",lambda c:(c.parts/"part0.inc").write_bytes(b"other"))
    test("part-intent","delivered",lambda c:alter(c.parts/"part1.intent.json",lambda a:a.update(sha256=H(b"bad"))))
    test("part-chain","delivered",lambda c:alter(c.parts/"part1.json",lambda a:a["data"].update(previous="0"*64)))
    test("delivery-generation","delivered",lambda c:alter(c.f/"delivery.json",lambda a:a.update(generation="f"*32)))
    test("postseal-receipt","calendar",lambda c:alter(c.parts/"part0.json",lambda a:a.update(ended=80)))
    test("ledger-during-wait","calendar",lambda c:c.ledger.write_bytes(b'{}\n'))
    test("interval-unknown","calendar",lambda c:(c.f/"interval281.error.json").touch())
    test("ambiguous-clock","refused",lambda c:bad_calendar(c,lambda d:d.update(end=0)))
    test("wrong-boot","refused",lambda c:bad_calendar(c,lambda d:d.update(boot="other")))
    test("lost-identity","refused",lambda c:bad_calendar(c,lambda d:d["thermal351"].update(identity_ok=False)))
    test("bad-code","refused",lambda c:bad_calendar(c,lambda d:d["thermal351"]["codes"][-1].__setitem__(1,1)))
    test("no-cards","refused",lambda c:bad_calendar(c,lambda d:d["thermal351"].update(cards=[])))
    test("hot-claimed-ok","refused",lambda c:bad_calendar(c,lambda d:d["thermal351"].update(stock_ok=True)))
    test("conflicting-timer","refused",lambda c:alter(c.issue/"calendar-check.json",lambda a:a.update(conflicts=[])),"timers")
    test("unbound-read","refused",lambda c:alter(c.issue/"calendar.intent.json",lambda a:a.update(sha256=H(SEED))))
    test("duplicate-key","refused",lambda c:(c.issue/"calendar.json").write_bytes(b'{"data":{},"data":{}}'))
    test("missing-answer","refused",lambda c:(c.issue/"calendar.json").unlink())
    test("error","refused",lambda c:(c.issue/"calendar.uncertain.json").touch())
    test("unknown-run","refused",lambda c:(c.q/"run.json").unlink())
    test("changed-binding","inspect",lambda c:alter(c.f/"binding.json",lambda a:a.update(event="tampered")))
    test("release-changed","inspect",lambda c:(c.f/"release"/"worker25.py").write_bytes(b"changed"))
    test("ambiguous-root","inspect",lambda c:(c.f/"intent.json").symlink_to("dangling"))
    test("already-linked","inspect",lambda c:os.link(c.f/"A.json",c.j/"alias"))
    test("modify-calendar","dispose",lambda c:alter(c.issue/"calendar.json",lambda a:a.update(ended=23)))
    test("spent","dispose",lambda c:c.spent.touch())
    test("pending","settled",lambda c:c.slot.symlink_to("missing"))
    test("ledger-issued","settled",lambda c:c.ledger.write_bytes(u.wire(dict(operation=c.operation))+b"\n"))
    test("another-owner","receipt",lambda c:c.op.write_bytes(b"changed"))
    test("ambiguous-issue","settled",lambda c:(c.issue/"launch.intent.json").touch())
    test("stop-before-dispose","dispose",lambda c:(c.j/"STOP").touch())
    test("late-competitor","dispose",lambda c:(c.f.parent/"b901"/u.TRACK).mkdir(parents=True))
    for k in ("intent.json","issued.json","closed.json","uncertain.json","window.json","worker-retire","returned.json"):
        test("effect-"+k,"inspect",lambda c:(c.f/k).touch())
    for k in ("stage.intent.json","stage.json","ready.json","launch.json","observe.json"):
        test("issue-"+k,"dispose",lambda c:(c.issue/k).touch())
    for k in ("empty-log","rank","lost","digest",0,1,2,3,4,5,6,7,8):
        test("tree-"+str(k),"inventory",lambda c:bad_tree(c,k))
    for k,v in dict(locked=False,holders=1,maps=1,runners=1,launches=1,total=False,tag="bad",parent=[2,40],
                    independent=False,open_before=False,open_after=False,released=False,
                    before=[12,7,12,3],after=[80010,7,10,3]).items():
        test("snapshot-"+k,"inventory",lambda c:c.reply.update({k:v}))
    test("bad-witness-no-retry","inventory",reject_with_bad_witness)
    test("modified-snapshot","dispose",lambda c:alter(c.q/"inventory.observed",lambda a:a.update(holders=1)))
    test("lost-claim","receipt",lambda c:(c.q/"dispose.json").unlink())
    for k,v in dict(holders=1,maps=1,runners=1,launches=1,missing=False,removed=29,directories=5,
                    archived="bad",inventory="bad",tag="bad",after=[90100,8,12,3],open_after=False).items():
        test("receipt-"+k,"receipt",lambda c:c.reply.update({k:v}))
    test("lost-receipt","settled",lambda c:(c.q/"receipt.observed").unlink())
    test("forged-refusal","settled",lambda c:alter(c.q/"refused.json",lambda a:a.update(reason="timers")))
    test("late-intent","settled",lambda c:(c.f/"intent.json").touch())
    test("post-witness-change","settled",lambda c:alter(c.q/"receipt.observed",lambda a:a.update(missing=False)))
    return passed


if __name__=="__main__":
    result = run()
    print(u.wire(dict(count=len(result),passed=result)).decode())
