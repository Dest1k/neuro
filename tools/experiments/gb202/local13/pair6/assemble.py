"""Build the LOCAL13 private pair from the pinned unmodified TCPACK14 distribution."""
import ast
import json
from pathlib import Path
import runpy
import sys

HERE = Path(__file__).resolve().parent
P = runpy.run_path(str(HERE.parent / "bind4/prepare.py"))
require, once, function, sha = (P[k] for k in ("require", "once", "function", "sha"))
HISTORY = ("chain", "closed", "refused", "archived", "expired", "success", "deferred", "refusal12")
HOST = ("authority.py", "preflight.py", "control.py", "wire.py")


def load(p):
    return json.loads(p.read_bytes())


def live_ct_archive(root):
    # The archive name is local. Verify the pinned closed preview by content.
    preview, = (root/"bcjoin5").glob("bc55-*/preview.json")
    P["verified"](preview, "2ba21d657b9a9e79bca049074b92fd2f488dcf966dbade3bee1dbabec94d8347")
    return preview.parent


def construct(root, observation, instance, boot):
    previous = load(live_ct_archive(root)/"preview.json")["result"]
    original = P["verified"](root/"tcpack14/guest.py", P["GUEST"]).decode()
    device = previous["device"]
    # Reuse the automatic startup receipt as data. The BIND4 model and its
    # sealed controller are neither copied into the program nor executed.
    fixture, _, _ = P["prepare"](root, observation, device, instance, boot)
    data = ast.parse(fixture).body
    config, proof = [ast.literal_eval(node.value) for node in data[1:3]]
    require(previous["boot"] == ast.literal_eval(data[3].value), "archive origin")
    a = observation["binding"]
    require(config["ranks"] == sorted(config["ranks"]), "rank ordering")
    offsets = []
    for left, point, right in observation["beats"]:
        require(left <= right < left + 10_000_000, "clock sample")
        offsets.append(point-left)
    require(len(offsets) == 2 and abs(offsets[0]-offsets[1]) < 20_000_000, "clock drift")
    births = {int(v["props"]["MainPID"]):v["birth"] for v in a["services"].values()}
    births.update({row[2]:row[3] for row in a["board"]["workers"]})
    births.update(dict(a["listeners"].values()))
    require(len(births) == 9, "process roster")
    # Generation tags that change with legitimate stock activity are bound
    # at preview and rechecked at handoff, T and C. Never guess a future tag.
    bound = sha(json.dumps([a, observation["beats"], P["KIT"], "sol", "GPU0", "t", "c"],
                           sort_keys=True).encode())
    lines = dict(CONFIG=config, EVIDENCE=proof, ARCHIVED_BOOT=previous["boot"],
                 LOCAL=dict(board=a["board"], instance=instance), BOUND=bound,
                 BIRTHS=sorted(births.items()), INITIAL=offsets[0])
    src = "".join(f"{k}={v!r}\n" for k,v in lines.items()) + original.split("\n", 2)[2]
    src = once(src, "seq=55),'gate'", f"seq={a['gate']['seq']}),'gate'")
    for name in HISTORY:
        src = once(src, f"history_{name}(raw,boot())", f"history_{name}(raw,ARCHIVED_BOOT)")
    src = once(src, " def read_archive():", " def read_archive():\n  need(boot()==CONFIG['boot']!=ARCHIVED_BOOT,'boot scope')")
    listener, = [line for line in original.splitlines() if line.startswith(" DOCKER=listeners[")]
    src = once(src, listener,
               listener + "\n need(DOCKER==%d,'listener identity')" % a["listeners"]["local"][0])
    # Select a different admission method only in this separately hashed derivative.
    src = once(src, function(original, "within"), "def within(params):local_within(params)\n")
    for old in ("with proc_lock:clock_ok()", "  clock_ok()\n", " clock_ok();clear_os()", ";clock_ok()"):
        src = once(src, old, old.replace("clock_ok()", "local_processes()"))
    # Reuse only the approved post-return route and expected result.
    route = P["verified"](root/"gate64e/job.py", "0204384089692227df5e6e6a13dab82542d922309fcd59e3b1cf30a00fb2d356").decode()
    expected, = [s for s in route.splitlines() if s.startswith("MODEL58=")]
    smoke = expected + "\n" + function(route, "verify_smoke58") + function(route, "measure58")
    src = once(src, "def preview(n):", smoke + "\ndef preview(n):")
    src = once(src, " if op=='status':return gather(n)", """ if op=='status':return gather(n)
 if op=='resources':return resource_check(n,params)
 if op=='smoke':return returned_check(n,params)""")
    src = once(src, "def preview(n):", (HERE/"local_guest.inc").read_text()+"\ndef preview(n):")
    src = once(src, " return dict(history=history,boot=boot(),gen=list(gen),",
               " t=now()\n return dict(bound=BOUND,offer=stamp_bound(t),history=history,boot=boot(),gen=list(gen),")
    src = once(src, "device=digest(uuid.encode()),t=now(),ref=", "device=digest(uuid.encode()),t=t,ref=")
    src = once(src, "    after=time.monotonic_ns()\n    if self.fault",
               "    after=time.monotonic_ns()\n    delta()\n    if self.fault")
    src = once(src, "  ready['prehold_ns']=_bc_elapsed",
               "  ready['local']=stamp_bound(ready['t'])\n  ready['prehold_ns']=_bc_elapsed")
    src = once(src, "token=dict(issue=n,ready_sha=", "token=dict(ticket=params['ticket'],issue=n,ready_sha=")
    src = once(src, " return dict(go=digest(ac.verify(stamp(n,'go'))),inv=inv)",
               " return after_t(n,r,plan,digest(ac.verify(stamp(n,'go'))))")
    src = once(src, " if op=='grant':return authorize(params)",
               " if op=='grant':return authorize(params)\n if op=='grant_c':return authorize_c(params)")
    src = once(src, "dict(start=t,end=z,t=tclear,pid=",
               "dict(start=t,end=z,t=tclear,next=stamp_bound(tclear) if stage=='t' else None,pid=")
    src = once(src, " limits(g,False);resident()\n def bind(p):",
               " take_stage(g,stage)\n limits(g,False);resident()\n def bind(p):")
    src = once(src, "    proc=spawn()", """    check_edge(self)
    self.local_drain(0)
    self.check()
    need(not self.loc.unknown and counter(self.ad)==0 and self.fault is None,'withdrawn')
    need(row[1]<=time.monotonic_ns()<min(t[1]+100_000_000,self.command_end,self.go_until),'late edge')
    proc=spawn()""")
    src = once(src, "   try:return sp.Popen(args,pass_fds=", """   check_edge(g)
   need(time.monotonic_ns()<g.command_end-7_400_000_000,'late after proof')
   try:return sp.Popen(args,pass_fds=""")
    src = once(src, "tags=['enter','hold-intent'", "tags=['cgrant','enter','hold-intent'")
    for name in ("clock_ok", "restore", "verify_return", "release_gate", "return_state",
                 "idle_status", "history_chain", "history_names", "history_success", "history_deferred",
                 "history_refusal12", "x_verify", "x_preflight", "unit_ok", "resident"):
        require(function(src, name) == function(original, name), "guard drift "+name)
    require(src.count("clock_ok()") == 1 and src.count("local_processes()") >= 7, "guard routing")
    compile(src, "guest.py", "exec")
    return src.encode(), bound


def build(root, private, destination):
    root, private, destination = map(Path, (root,private,destination))
    obs = load(private/"binding.json")["data"]
    boot = obs["binding"]["boot"]
    # The independent site reference uses a stripped UUID. The observation
    # checks that digest before returning the LF-inclusive digest used here.
    identity = load(root/"authority64/resume12/bootref12.json")
    src, bound = construct(root, obs, identity["instance"], boot)
    files = {f:(HERE/f).read_bytes() for f in HOST}
    files["guest.py"] = src
    hashes = {k:sha(v) for k,v in files.items()}
    manifest = dict(schema="local13-pair6-v1", inputs=sha((private/"binding.json").read_bytes()),
                    files=hashes, operator=P["OPERATOR"], boot=boot, binding=bound, kit=P["KIT"])
    files["manifest.json"] = json.dumps(manifest, sort_keys=True).encode()
    destination.mkdir(mode=0o700)
    for name,raw in files.items():
        with (destination/name).open("xb") as out:
            out.write(raw)
    print("version", sha(files["manifest.json"]), "guest", hashes["guest.py"])


if __name__ == "__main__":
    build(*sys.argv[1:])
