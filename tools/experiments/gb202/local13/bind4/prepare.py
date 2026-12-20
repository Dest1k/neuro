"""Offline reissue of pinned TCPACK14 guards. Production entry points stay sealed."""
import ast
import hashlib
import json
from pathlib import Path
import re
import runpy

here = Path(__file__).parent
trial = runpy.run_path(str(here/"trial.py"))
require = trial["require"]
fingerprint = trial["fingerprint"]
GUEST = "679184f440cf0922867ce7f8fcd36479ac9223c2ee9ab0ce3164dd6aa31cebba"
OPERATOR = "4548961c32115d2250226919723131007f6c1503a316fcfef2733cce69954940"
ARCHIVES = {"tcpack14": ("fd19790ce4d9d1295e720a324133229a1e3ec567b9c303679bf77381ae79880b", 73),
            "livect14": ("c05ca1a099fd23bd8dd6f9bc9753993b972b42c0236cccf2c948c9898ad28fc7", 16)}
KIT = "1a59fab0a1d0368eef20d2d2e13324d9c969c3879ccad322e6193601f41a282d"
SEAL = "raise SystemExit('BIND4 offline: no live transport')\n"


def sha(data):
    return hashlib.sha256(data).hexdigest()


def verified(path, pin):
    require(path.resolve(strict=True) == path and path.is_file(), "not a regular input")
    raw = path.read_bytes()
    require(sha(raw) == pin, "source changed")
    return raw


def check_manifest(folder, pin, count):
    names = set()
    for line in verified(folder/"SHA256SUMS", pin).decode().splitlines():
        digest, name = line.split("  ")
        p = folder/name
        require(not Path(name).is_absolute() and ".." not in p.parts and p not in names,
                "manifest path")
        verified(p, digest)
        names.add(p)
    require(len(names) == count, "membership")


def once(src, before, after):
    require(src.count(before) == 1, "source contract")
    return src.replace(before, after)


def binding(obs, old, device, machine, boot):
    a = obs["binding"]
    require(obs["stable"] is True and a["instance"] == machine, "VM")
    require(a["boot"] == boot and boot != old["boot"], "boot")
    require(a["deps"] == old["deps"] and a["revoke"] is False and
            a["inflight"] is False, "dependencies or recovery")
    sv = a["services"]
    require(sv.keys() == old["services"].keys(), "unit set")
    props = {k: v["props"] for k, v in sv.items()}
    for k, v in props.items():
        require(v.keys() == old["services"][k].keys() and v["ActiveState"] == "active"
                and v["SubState"] == "running" and v["Job"] == "" and int(v["MainPID"]) > 1
                and re.fullmatch("[a-f0-9]{32}", v["InvocationID"]) and sv[k]["birth"] > 0,
                "service")
    require(len({v["InvocationID"] for v in props.values()}) == 4, "inconsistent invocations")
    gate = a["gate"]
    require(gate["mode"] == "service" and gate["owner"] == props["server-model"]["InvocationID"]
            and type(gate["seq"]) is int and gate["seq"] > 0
            and all(gate[k] is True for k in ("receipt", "accepted", "running", "matched")),
            "model receipt")
    board = a["board"]
    require(len(board["devices"]) == len(set(board["devices"])) == 4
            and board["devices"][0] == device, "assigned board")
    workers = board["workers"]
    require([w[:2] for w in workers] == [[i, i] for i in range(4)]
            and len({w[2] for w in workers}) == 4
            and all(w[2] > 1 and w[3] > 0 for w in workers), "rank identity")
    entry = a["listeners"]
    require(set(entry) == {"local", "proxy"} and
            entry["proxy"] == [int(props["inference-auth-proxy"]["MainPID"]),
                               sv["inference-auth-proxy"]["birth"]] and
            entry["local"][0] > 1 and entry["local"][1] > 0, "ingress")
    require(obs["start"]["gen"] == obs["end"]["gen"] and
            all(obs[k]["ok"] is True and obs[k]["hold"] is False for k in ("start", "end")),
            "generation changed")
    return dict(boot=boot, services=props, deps=old["deps"], ranks=[w[2] for w in workers])


def repin(text, a, cfg, archived_boot):
    """Keep the original calendar and checked archive. Change only current identity."""
    first, second, rest = text.split("\n", 2)
    require(first.startswith("CONFIG=") and second.startswith("EVIDENCE="), "source layout")
    proof = ast.literal_eval(second.split("=", 1)[1])
    i, j = proof.index("def current():"), proof.index("def logstats():")
    # Keep the old implementation for historical review only. The new one
    # verifies the current automatic startup instead of replaying its origin.
    new = '''def current():
 checked_archive()
 store.ensure_clean()
 g=store.read();m=h.machine()
 assert g==pg.Gate(q,'service',owner=m['InvocationID'],seq=SEQUENCE)
 assert m['MainPID']==MODEL_PID and m['InvocationID']==OWNER
 assert host.power() and m['ActiveState']=='active' and m['SubState']=='running'
 assert sha(ac.verify(store.file))==GATE_SHA
 assert sha(ac.verify(data/(g.owner+'.json')))==RECEIPT_SHA
 state()
 h.check_install(m)
 assert docker.check(q,h.ROLE,True)[:2]==(True,'running')
 assert not h.ca.inspect('server-model')['State']['OOMKilled']
 return ac.status()
'''
    gate = a["gate"]
    original = proof[i:j]
    archived = original.split(" store.ensure_clean()")[0].replace("def current():", "def checked_archive():")
    require("prior.gate" in archived and "closed.json" in archived, "old receipt")
    new = archived + "\n" + new
    constants = dict(SEQUENCE=gate["seq"], MODEL_PID=cfg["services"]["server-model"]["MainPID"],
                     OWNER=gate["owner"], GATE_SHA=gate["digest"], RECEIPT_SHA=gate["proof_sha"])
    proof = (proof[:i] + "\n".join(f"{k}={v!r}" for k, v in constants.items()) + "\n" +
             new + proof[i:j].replace("def current():", "def archived_current():") + proof[j:])
    proof = once(proof, "start=get('start-intent.json')['t'][0]",
                 "start=datetime.datetime.fromisoformat(read(data/(OWNER+'.json'))['started'].replace('Z','+00:00')).timestamp()")
    compile(proof, "receipt", "exec")
    rest = once(rest, "seq=55),'gate'", f"seq={gate['seq']}),'gate'")
    for name in ("chain", "closed", "refused", "archived", "expired", "success", "deferred", "refusal12"):
        rest = once(rest, f"history_{name}(raw,boot())", f"history_{name}(raw,ARCHIVED_BOOT)")
    rest = once(rest, " def read_archive():", """ def read_archive():
  need(boot()==CONFIG['boot']!=ARCHIVED_BOOT,'boot scope')""")
    # Consume outside the VM before the board and demand checks. At the final
    # edge require the same binding and a still-current independent interlock.
    rest = once(rest, "    begin(t)\n    # A fresh", """    begin(t)
    bind4_spend(t)
    # A fresh""")
    rest = once(rest, "    proc=spawn()", """    bind4_interlock()
    bind4_witness()
    self.local_drain(0)
    self.check()
    stamp=time.monotonic_ns()
    need(row[1]<=stamp<t[1]+100_000_000 and stamp<min(self.command_end,self.go_until),'late interlock')
    need(not self.loc.unknown and counter(self.ad)==0 and self.fault is None,'withdrawn')
    proc=spawn()""")
    rest = once(rest, "  for stage in ('t','c'):run_one(n,g,stage,uuid)",
                """  for stage in ('t','c'):
   bind4_select(n,stage,inv,uuid)
   run_one(n,g,stage,uuid)
   bind4_finish(stage,read(n+'-'+stage+'.clear'))""")
    closed = """def unbound(*args):
 raise RuntimeError('BIND4 requires independently verified release and fencing')
bind4_select=bind4_spend=bind4_interlock=bind4_witness=bind4_finish=unbound
"""
    out = SEAL + f"CONFIG={cfg!r}\nEVIDENCE={proof!r}\nARCHIVED_BOOT={archived_boot!r}\n" + closed + rest
    compile(out, "sealed-guest", "exec")
    return out


def prepare(root, obs, device, machine, boot):
    """Use private verified inputs. Return inert sources to the private caller only."""
    for name, (digest, size) in ARCHIVES.items():
        check_manifest(root/name, digest, size)
    check_manifest(root/"bcexit7"/"c1-bcexit7-r1", KIT, 29)
    old = verified(root/"tcpack14"/"guest.py", GUEST).decode()
    op = verified(root/"tcpack14"/"operator.py", OPERATOR).decode()
    config = ast.literal_eval(ast.parse(old).body[0].value)
    rebound = binding(obs, config, device, machine, boot)
    active = repin(old, obs["binding"], rebound, config["boot"])
    require("X_SHA="+repr(KIT) in active, "kit changed")
    for guard in ("clock_ok", "authorize", "restore", "verify_return", "release_gate",
                  "idle_status", "history_chain", "history_names", "history_success",
                  "history_deferred", "history_refusal12", "x_verify", "unit_ok"):
        require(function(old, guard) == function(active, guard), "guard changed")
    require("for stage in ('t','c'):" in active and "time.time()+325<plan['deadline']" in active,
            "original order or calendar")
    for name in ("admit", "checked_ready", "current_pins", "history_scope", "checked_wire"):
        function(op, name)
    # Bind the original controller as a sealed reference. It still refuses to
    # issue against a different charter or authority. No conversion of live IDs.
    require("NTPSynchronized" in function(op, "admit"), "missing UTC check")
    identity = fingerprint(dict(schema="offline-bind4-v1", role="sol", gpu=0, device=device,
                                kit=KIT, binding=obs["binding"], generations=obs["end"]["gen"],
                                closed=ARCHIVES, guest=sha(active.encode()), operator=OPERATOR,
                                stages=sha((here/"trial.py").read_bytes())))
    # The offline operator has no admission method. The former CLI is retained
    # after a second hard stop for the calendar and wire compatibility checks.
    adapter = """def bind4_operator(ledger, observed_key, generation, pair, trial_type):
    if observed_key != BOUND or type(generation) is not int or generation <= 0:
        raise ValueError('stale binding')
    if not pair.startswith('offline-'):
        raise ValueError('only a synthetic rehearsal')
    return trial_type(ledger, pair, observed_key, generation)
"""
    host = SEAL + f"BOUND={identity!r}\n" + adapter + SEAL + op
    compile(host, "sealed-host", "exec")
    return active, host, identity


def function(text, name):
    lines = text.splitlines(keepends=True)
    f, = (v for v in ast.parse(text).body if isinstance(v, ast.FunctionDef) and v.name == name)
    return "".join(lines[f.lineno-1:f.end_lineno])
