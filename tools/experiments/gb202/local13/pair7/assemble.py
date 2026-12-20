"""Rebuild from the approved sources. No site access or operations during assembly."""
import hashlib
import json
from pathlib import Path
import runpy
import sys

HERE = Path(__file__).resolve().parent
BASE = HERE.parent/"pair6"
OLD = "1ccbd3dae948374ba8eef1ebda26c64b783ede50b463196e53666e0880bdac60"
MONITOR = "4d89a53edbdbd50e0d7157b43ab8009a6d8d09544f88f8bc6856092b3826bf0e"
SOURCES = {
    "assemble.py": "53f17d151a22a785ec799428ad9f4e2c9d152aa0d2533ba0123a6cf3a6146b04",
    "local_guest.inc": "8f87f44cb4b827d4363f9a5613bf277657aa0e93bf28463701f5531b4d776749",
    "authority.py": "c205ac2b85ec7bb8b19ce60a65222985b1dc84574d31a3e7166cc2554c8950d1",
    "preflight.py": "ada7b7b0b8e3a2a768dcef42e1f3898d48720ab57eda2fa0d5f6545b90c70024",
    "control.py": "beb044cebed7b62a7e4ce294ce7487dcacf4476c983bd019610530d576766335",
    "wire.py": "f25784f523be318fbd806f01319edd7c40f5f24c70d3f1682a0e649f46d2ac68",
    "../bind4/prepare.py": "324790d928d3481e08b8a5865d3ea0d28e38d18fa502fab5fa0d1f1a9aa10dd9",
    "../bind4/trial.py": "075b22e4ac5d30d72b6b119f0b03824fd732aada8cdede1f531e5dc553ced769",
}


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def ensure(ok, text):
    if not ok:
        raise ValueError(text)


def template(key):
    path = (BASE/key).resolve()
    ensure(path.is_relative_to(HERE.parent), "outside source tree")
    raw = path.read_bytes()
    ensure(sha(raw) == SOURCES[key], "changed template "+key)
    return raw.decode()


for name in SOURCES:
    template(name)
parent = runpy.run_path(str(BASE/"assemble.py"))
P, live_ct_archive, function = (parent[k] for k in ("P", "live_ct_archive", "function"))
once = P["once"]


def build(root, private, destination):
    ensure(__debug__ and sys.flags.isolated and sys.flags.dont_write_bytecode, "use python3 -IB")
    root, private, destination = map(Path,(root,private,destination))
    evidence = private.parent/"pair6/accept1"
    verify = runpy.run_path(str(HERE/"reference.py"))["verify"]
    current = verify(evidence/"package", evidence/"effect.json")
    observation = parent["load"](private/"binding.json")["data"]
    live = observation["binding"]
    ensure(live["telemetry_file"] == current != OLD, "unqualified telemetry executable")
    identity = parent["load"](root/"authority64/resume12/bootref12.json")
    # New process and boot binding, no previous private bundle or issue input.
    old, bound = parent["construct"](root,observation,identity["instance"],live["boot"])
    original = P["verified"](root/"livect10/read-monitor.py",MONITOR).decode()
    monitor = once(original,OLD,current)
    guest = once(old.decode(),OLD,current)
    ensure(once(guest,current,OLD).encode()==old and once(monitor,current,OLD)==original,
           "unexpected program difference")
    ensure(current in guest[guest.index("class MetricsRead:"):guest.index("def owned(")],
           "wrong guest check")
    preflight = once(template("preflight.py"),MONITOR,sha(monitor.encode()))
    preflight = once(preflight,'root / "livect10/read-monitor.py"',
                     'Path(__file__).resolve().with_name("monitor.py")')
    # A new acceptance, issue directory, manifest and reply. The original
    # exchange, independent return, budgets and watchdog are unchanged.
    authority = template("authority.py").replace("PAIR6","PAIR7").replace("_pair6_peer","_pair7_peer")
    control = once(template("control.py"),"PAIR6-READY1","PAIR7-READY1")
    control = once(control,"authority64/local13/pair6","authority64/local13/pair7")
    control = once(control,"local13-pair6-v1","local13-pair7-v1")
    programs = {"authority.py":authority, "control.py":control, "preflight.py":preflight,
                "wire.py":template("wire.py"), "guest.py":guest, "monitor.py":monitor}
    for key,text in programs.items():
        compile(text,key,"exec")
    files = {k:v.encode() for k,v in programs.items()}
    manifest = dict(schema="local13-pair7-v1", inputs=sha((private/"binding.json").read_bytes()),
                    files={k:sha(v) for k,v in files.items()}, operator=P["OPERATOR"],
                    boot=live["boot"], binding=bound, kit=P["KIT"], telemetry=current)
    files["manifest.json"] = json.dumps(manifest,sort_keys=True).encode()
    destination.mkdir(mode=0o700)
    for name,data in files.items():
        with (destination/name).open("xb") as out:
            out.write(data)
    print("version",sha(files["manifest.json"]),"guest",sha(files["guest.py"]),
          "monitor",sha(files["monitor.py"]))


if __name__ == "__main__":
    build(*sys.argv[1:])
