"""Use only local disposable pipes. Neither PVE nor an SSH process is invoked."""
import hashlib
import json
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import time

CHILD = r"""
import sys,time,json,pathlib,hashlib
mode,target,codec = sys.argv[1:]
if mode=='slow':
 time.sleep(3.2)
print('X' if mode=='bad' else 'R',end='',flush=True)
d=sys.stdin.buffer.read()
if not d: sys.exit()
assert len(d)==68+int.from_bytes(d[:4],'big')
assert hashlib.sha256(d[68:]).hexdigest().encode()==d[4:68]
with pathlib.Path(target).open('xb') as f: f.write(d[68:])
if mode=='loss': sys.exit(1)
if mode=='revoke': time.sleep(4)
if mode=='badcodec': codec='[]'
n=1_000_000
row=dict(codec=json.loads(codec),result={},start=[1,0,0],end=[1.001,n,n])
print(json.dumps({'exited':1,'exitcode':0,'out-data':json.dumps(row)}))
"""


def run(w,mode,tmp):
    archive = w["encode"](b"def dispatch(args,src): return {}")
    args = dict(op="arm")
    payload, codec = w["body"](archive,args)
    target = tmp/mode
    calls,records,edges=[],[],[]
    def channel(cmd,limit):
        assert not calls and limit==21
        calls.append(True)
        return subprocess.Popen([sys.executable,"-IB","-c",CHILD,mode,target,json.dumps(codec)],
                                stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,bufsize=0)
    def guard():
        if mode=="revoke" and target.exists():
            raise RuntimeError("recalled")
    def edge(t):
        assert not target.exists()
        edges.append(t)
        if mode=="stale":
            raise RuntimeError("stale")
    w["exchange"].__globals__["channel"] = channel
    start=time.monotonic()
    try:
        w["exchange"]([],archive,args,guard,records.append,edge)
    except (AssertionError,RuntimeError,ValueError):
        assert mode!="ok"
    else:
        assert mode=="ok"
    assert len(calls)==1 and len(edges)==int(mode not in ("bad","slow"))
    assert target.exists()==(mode in ("ok","loss","revoke","badcodec"))
    if target.exists():
        assert target.read_bytes()==payload
    if mode=="revoke":
        assert time.monotonic()-start<2
    assert len(records)==int(mode=="ok")
    if records:
        a=records[0]
        assert a["opening_boot"]<=edges[0]<=a["sent_boot"]<a["received_boot"]
    print(mode,"passed")


if __name__=="__main__":
    assert __debug__ and sys.flags.isolated and sys.flags.dont_write_bytecode
    w=runpy.run_path(str(Path(sys.argv[1])/"wire.py"))
    with tempfile.TemporaryDirectory() as tmp:
        for mode in ("ok","bad","badcodec","loss","stale","revoke","slow"):
            run(w,mode,Path(tmp))
