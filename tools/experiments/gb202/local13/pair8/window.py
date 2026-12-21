"""Transient supervisor for one approved operation. SITE is supplied by the offline builder."""
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import subprocess as sp
import sys
import time

NS = 10**9
BASE = Path("/example/runtime-window1")
UNIT = "runtime-window1"
SCRIPT = BASE/"window.py"
TRIAL = Path("/example/trial-archive")
NFT = "/usr/sbin/nft"
PY = "/usr/bin/python3"
BOOT = Path("/proc/sys/kernel/random/boot_id")


def now():
    return time.clock_gettime_ns(time.CLOCK_BOOTTIME)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def record(name, row):
    body = json.dumps(row,sort_keys=True,allow_nan=False).encode()
    file = BASE/(name+".json")
    tmp = file.with_suffix(".pending")
    with tmp.open("xb") as out:
        out.write(body)
        out.flush()
        os.fsync(out.fileno())
    os.link(tmp,file)
    tmp.unlink()


def have(key):
    return (BASE/(key+".json")).is_file()


def read(key):
    return json.loads((BASE/(key+".json")).read_bytes())


def command(*args, timeout=3):
    return sp.check_output(args,stderr=sp.DEVNULL,text=True,timeout=timeout).strip()


def table(n):
    assert re.fullmatch("bc55-[a-f0-9]{24}",n)
    return "solmaintp8"+n[5:17]


def present(tag):
    return "table ip "+tag in command(NFT,"list","tables").splitlines()


def validate(plan):
    assert sha(BOOT.read_bytes()) == plan["boot"] == PIN
    assert sha(SCRIPT.read_bytes()) == plan["script"]
    assert plan["issue"] == "bc55-"+plan["authority"][:24]
    assert all(re.fullmatch("[0-9a-f]{64}",plan[k]) for k in ("authority","seal","script"))
    assert BASE.resolve(strict=True) == BASE and BASE.stat().st_uid == 0 and BASE.stat().st_mode == 0o40700


def revoked(n):
    return (have("closing") or have("open") or (TRIAL/"REVOKE").exists() or
            any((TRIAL/(n+"."+s)).exists() for s in ("cancel","failure","post","complete","release")))


def require_active():
    plan = read("plan")
    validate(plan)
    assert not revoked(plan["issue"])
    if have("entry"):
        assert 0 <= now()-read("entry")["start"] < 84*NS
        assert present(table(plan["issue"]))


def commit(count):
    require_active()
    assert now()-read("armed")["at"] < 23*NS and now()-read("plan")["created"] < 30*NS
    t = now()
    record("entry",dict(start=t,clients=count))
    assert not revoked(read("plan")["issue"]) and now()-t < NS//4
    return t


def site(plan):
    ns = dict(__name__="window_checks",tag=table(plan["issue"]),UNIT=UNIT,commit=commit,
              require_active=require_active,record=record,now=now,NS=NS)
    exec(compile(SITE,"checked_site","exec"),ns)
    return ns


def reopen(n):
    # No inference, GPU ownership, network channel or telemetry dependency.
    # This command can only remove the one temporary table. All targets
    # additionally expire in the kernel even if the manager is lost.
    tag = table(n)
    if present(tag):
        command(NFT,"delete","table","ip",tag)
    assert not present(tag)


def post(n):
    if not have("entry"):
        record("no-cut",dict(at=now()))
        return
    try:
        record("closing",dict(at=now()))
    finally:
        reopen(n)
    record("opened",dict(at=now()))
    plan = read("plan")
    validate(plan)
    assert n == plan["issue"]
    scope = site(plan)
    env = dict(clock=now,stock=scope["stock"],record=record,verify=scope["verify_smoke58"],
               measure=scope["measure58"],sleep=time.sleep)
    verify_reopened(n,read("entry")["start"],env)
    assert not present(table(n))
    record("done",dict(at=now()))


def supervisor(n):
    plan = read("plan")
    validate(plan)
    assert n == plan["issue"] and not present(table(n))
    scope = site(plan)
    reader = scope["intake"](plan)
    props = dict(row.split("=",1) for row in command(
        "systemctl","show",UNIT,"-p","MainPID,ExecStopPost,RuntimeMaxUSec,TimeoutStopUSec,Restart,KillMode").splitlines())
    assert int(props["MainPID"]) == os.getpid() and props["RuntimeMaxUSec"] == "1min 55s"
    assert props["Restart"] == "no" and props["KillMode"] == "control-group"
    assert props["TimeoutStopUSec"] == "3min"
    assert props["ExecStopPost"].count("argv[]=") == 1
    assert "argv[]="+post_cmd(n) in props["ExecStopPost"]
    assert have("rehearsed") and now()-plan["created"] < 15*NS
    record("armed",dict(at=now(),pid=os.getpid(),birth=Path("/proc/self/stat").read_text().rsplit(")",1)[1].split()[19],inv=os.environ["INVOCATION_ID"]))
    while not have("go"):
        require_active()
        assert now()-read("armed")["at"] < 16*NS
        time.sleep(.1)
    assert read("go")["inv"] == read("armed")["inv"]
    require_active()
    t = scope["cut_and_drain"](plan,reader)
    while not revoked(n):
        age = now()-t
        if age >= 84*NS or (age >= 25*NS and not (TRIAL/(n+".intent")).is_file()):
            break
        time.sleep(.08)


def post_cmd(n):
    return f"{PY} -IB {SCRIPT} post {n}"


def rehearse(n):
    # Independent ExecStopPost on the same manager. Only a disposable marker.
    unit = UNIT+"-rehearsal"
    assert command("systemctl","show",unit+".service","-p","LoadState","--value") == "not-found"
    command("systemd-run","--unit="+unit,"--quiet","--collect","--service-type=exec",
            "-p","RuntimeMaxSec=3s","-p","TimeoutStopSec=3s","-p","Restart=no","-p","UMask=0077",
            "-p",f"ExecStopPost={PY} -IB {SCRIPT} cleanup-test {n}",
            PY,"-IB",str(SCRIPT),"test",n)
    proof = receipt("rehearsed",5)
    assert proof["killed"] is True and not (BASE/"test-marker").exists() and not present(table(n))


def run_unit(n):
    args = ["systemd-run","--unit="+UNIT,"--quiet","--collect","--service-type=exec"]
    props = ("RuntimeMaxSec=115s","TimeoutStopSec=180s","KillMode=control-group",
             "Restart=no","UMask=0077","ExecStopPost="+post_cmd(n))
    for prop in props:
        args += ["-p",prop]
    command(*args,PY,"-IB",str(SCRIPT),"watch",n,timeout=5)


def receipt(key, span):
    end = now()+span*NS
    while now()<end:
        assert not any(have(s) for s in ("fault","no-cut","closing","opened","unconfirmed","open"))
        if have(key):
            return read(key)
        time.sleep(.1)
    raise TimeoutError(key)


def report():
    keys = ("rehearsed","armed","entry","cut","drained","fault","no-cut","closing","opened","return-smoke-intent",
            "return-smoke-ok","verified","return-unconfirmed","unconfirmed","done")
    result = {k:read(k) for k in keys if have(k)}
    result["closed"] = present(table(read("plan")["issue"]))
    return result


def dispatch(params,src):
    assert __debug__ and sys.flags.isolated and os.geteuid()==0
    os.umask(0o077)
    n = params["issue"]
    tag = table(n)
    op = params["op"]
    if op == "arm":
        assert n == "bc55-"+params["authority"][:24] and sha(BOOT.read_bytes()) == PIN
        assert not present(tag) and not any(TRIAL.glob(n+"*"))
        assert command("systemctl","show",UNIT+".service","-p","LoadState","--value") == "not-found"
        BASE.mkdir(mode=0o700)
        with SCRIPT.open("xb") as f:
            f.write(src)
            f.flush()
            os.fsync(f.fileno())
        plan = dict(issue=n,seal=params["seal"],authority=params["authority"],script=sha(src),
                    boot=PIN,metrics=params["metrics"],created=now())
        record("plan",plan)
        validate(plan)
        rehearse(n)
        run_unit(n)
        return receipt("armed",13)
    plan = read("plan")
    assert all(params[k] == plan[k] for k in ("issue","authority","seal")) and sha(src)==plan["script"]
    if op == "reopen":
        if not have("open"):
            record("open",dict(at=now()))
        return report()
    if op == "readback":
        return report()
    assert op == "cut"
    validate(plan)
    assert read("armed") == params["armed"] and now()-read("armed")["at"] < 15*NS
    assert not have("entry") and not have("open") and not have("no-cut")
    record("go",dict(inv=params["armed"]["inv"],at=now()))
    return receipt("drained",17)


if __name__ == "__main__":
    action, issue = sys.argv[1:]
    assert __debug__ and os.geteuid()==0 and sys.flags.isolated
    try:
        if action == "test":
            (BASE/"test-marker").touch(exist_ok=False)
            os.kill(os.getpid(),signal.SIGKILL)
        elif action == "cleanup-test":
            (BASE/"test-marker").unlink()
            assert os.environ["EXIT_CODE"] == "killed" and os.environ["EXIT_STATUS"] in ("KILL","9")
            record("rehearsed",dict(at=now(),killed=True))
        elif action == "post":
            post(issue)
        else:
            assert action == "watch"
            supervisor(issue)
    except BaseException as exc:
        record("unconfirmed" if action=="post" else "fault",dict(at=now(),reason=type(exc).__name__))
        raise SystemExit(1)
