"""Build only the closed PAIR8-WINDOW1 path on the pinned PAIR7 baseline."""
import ast
import textwrap
import hashlib
import json
from pathlib import Path
import runpy
import sys
import tempfile

HERE = Path(__file__).resolve().parent
BASE = HERE.parent/"pair7"
PRIOR = "06209dc2ce1dafb5b2d18f5ca5347a77c04dcb675f3f56f210847defc738bdc4"


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def read(path, pin):
    raw = path.read_bytes()
    if sha(raw) != pin:
        raise ValueError("unexpected "+path.name)
    return raw


read(BASE/"assemble.py","4a291042c29e751db6fd241835408dcd90bf168f6c111e6f2023fc02945cfff0")
read(BASE/"reference.py","5b175c73c70bf0a7ca38cb7fb77e5d373e3d8b96b274ab71f3c0bd3c9721bf47")
parent = runpy.run_path(str(BASE/"assemble.py"))
P, live_ct_archive, function, once = (parent[k] for k in ("P","live_ct_archive","function","once"))


def extract(src, names):
    names = names.split()
    nodes = [f for f in ast.parse(src).body if getattr(f,"name",None) in names]
    assert len(nodes) == len(names)
    return "\n".join(ast.get_source_segment(src,f) for f in nodes)+"\n"


def make_window(root, guest):
    job = read(root/"gate64e/job.py","0204384089692227df5e6e6a13dab82542d922309fcd59e3b1cf30a00fb2d356").decode()
    base = ast.parse(guest).body
    config = ast.literal_eval(base[0].value)
    evidence = ast.literal_eval(base[1].value)
    names = ("text model acl groups48 cookies48 filter48 service_inodes48 observe_pairs48 "
             "socket_pairs48 _endpoint48 paired_window48 sample48 tcp28 ncheck complete26 "
             "clear26 demand clock verify_smoke58 measure58")
    source = evidence.split("def read(p)")[0]+ "\n".join(guest.splitlines()[i] for i in (0,3,5))
    source += "\nORIG='4e06f2be10ae38f13ce773135064bc65ea1bf4df59925c4ccecc063167eb8f2d'\n"
    source += """RANKS=CONFIG['ranks']
PROXY=int(CONFIG['services']['inference-auth-proxy']['MainPID'])
METRICS=None
MODEL58='d2c0457690d2f359209d456eb50260d812927696116c9fe1eb08b444b49329d3'
"""
    source += (HERE/"front.py").read_text()+(HERE/"boundary.py").read_text()
    source += extract(job,names)
    source += extract(guest,"digest Admission MetricsRead devices resumed status_ok generations")
    source += (HERE/"site.inc").read_text()
    compile(source,"checked_site","exec")
    prefix = f"PIN={config['boot']!r}\nSITE={source!r}\n"
    return prefix+(HERE/"return_check.py").read_text()+(HERE/"window.py").read_text()


def controller(src):
    src = once(src,"PAIR7-READY1","PAIR8-WINDOW1-READY1")
    src = once(src,"authority64/local13/pair7","authority64/local13/pair8")
    src = once(src,"local13-pair7-v1","local13-pair8-window1")
    src = once(src,"Sol-owner-current-idle-open-no-conflict","Sol-WINDOW1-current-exclusive-no-conflict")
    src = once(src,'    request["metrics"] = load(','''    window_packet = read(HERE/"window.py",manifest["files"]["window.py"])
    session = load("session.py")
    request["metrics"] = load(''')
    start = src.index('    pre_row = exchange("preview")')
    end = src.index('    smoke_ok = False',start)
    scope = src[start:end]
    scope = once(scope,'    pre = pre_row["result"]','''    pre = pre_row["result"]
    assert pre["gen"] == drained["gen"]''')
    scope = once(scope,'        interrupted = True','        interrupted = True\n        reopen()')
    end_tail = src.index('    tags = status["tags"]',end)
    return (src[:start]+'''    with session["window"](wire,window_packet,cmd,request,folder,save,live,guard,clock) as context:
        drained,reopen,final = context
'''+textwrap.indent(scope,"    ")+'''    assert session["check"](final) and state == "stock" and issued
'''+src[end_tail:])


def guest_guard(src):
    hook = (HERE/"guard.inc").read_text()
    src = once(src,"def active_local(n,plan):",hook+"\ndef active_local(n,plan):\n window8(n)")
    src = once(src,'  METRICS=plan["metrics"]','  window8(n,30,True)\n  METRICS=plan["metrics"]')
    src = once(src,"def local_within(params):\n n=params['issue']",
               "def local_within(params):\n n=params['issue']\n window8(n,24 if params['op'] in ('preview','launch') else 80)")
    return src


def build(root, private, destination):
    assert __debug__ and sys.flags.isolated and sys.flags.dont_write_bytecode
    prior = private.parent/"pair7"
    refused = json.loads(read(prior/"issue/preview.json",
        "25b88919c667bcf65d0222d8c269f72584446402a75706595ac766bf4a145b39"))
    assert refused["idle"]["active"] == refused["idle"]["queued"] == "present"
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)/"rebuilt"
        parent["build"](root,private,base)
        manifest = json.loads(read(base/"manifest.json",PRIOR))
        files = {k:read(base/k,pin) for k,pin in manifest["files"].items()}
    files["control.py"] = controller(files["control.py"].decode()).encode()
    authority = files["authority.py"].replace(b"PAIR7",b"PAIR8-WINDOW1").replace(b"_pair7_peer",b"_pair8w_peer")
    guest = files["guest.py"].decode()
    files.update({"authority.py":authority, "session.py":(HERE/"session.py").read_bytes(),
                  "window.py":make_window(root,guest).encode(), "guest.py":guest_guard(guest).encode()})
    for key,raw in files.items():
        compile(raw,key,"exec")
    manifest.update(schema="local13-pair8-window1",files={k:sha(v) for k,v in files.items()})
    files["manifest.json"] = json.dumps(manifest,sort_keys=True).encode()
    destination.mkdir(mode=0o700)
    for name,data in files.items():
        with (destination/name).open("xb") as out:
            out.write(data)
    print("PAIR8 WINDOW1",sha(files["manifest.json"]),"guest",sha(files["guest.py"]),
          "window",sha(files["window.py"]))


if __name__ == "__main__":
    build(*map(Path,sys.argv[1:]))
