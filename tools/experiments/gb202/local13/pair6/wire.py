"""One checked exchange. Never retry a submission on a lost response."""
import base64
from concurrent.futures import ThreadPoolExecutor, wait
from hashlib import sha256
import inspect
import json
import lzma
import re
import subprocess
import time

NS = 10**9


def clock():
    return time.clock_gettime_ns(time.CLOCK_BOOTTIME)


def pack(value):
    return json.dumps(value, separators=(",", ":"), allow_nan=False).encode()


def unpack(blob, size, expected):
    compressed = base64.b85decode(blob)
    assert base64.b85encode(compressed) == blob
    decoder = lzma.LZMADecompressor(format=lzma.FORMAT_XZ, memlimit=64 << 20)
    source = decoder.decompress(compressed, max_length=size+1)
    assert decoder.eof and not decoder.unused_data and len(source) == size
    assert sha256(source).hexdigest() == expected
    return source


def encode(src):
    encoded = base64.b85encode(lzma.compress(src, format=lzma.FORMAT_XZ, preset=6))
    identity = len(src), sha256(src).hexdigest()
    assert unpack(encoded, *identity) == src
    return encoded, identity


def body(archive, params):
    blob, (size, digest) = archive
    raw = pack(params)
    receipt = ["xz/b85", size, digest, sha256(raw).hexdigest()]
    payload = ("""import sys,base64,lzma,json,time,traceback
from hashlib import sha256
assert __debug__ and sys.flags.isolated and sys.flags.dont_write_bytecode
assert sys.executable=='/usr/bin/python3'
def now():
 return [time.time(),time.monotonic_ns(),time.clock_gettime_ns(time.CLOCK_BOOTTIME)]
start=now()
%s
codec=%r
src=unpack(%r,codec[1],codec[2])
raw=%r
assert sha256(raw).hexdigest()==codec[3]
ns=dict(__name__='guest_exchange')
try:
 exec(compile(src,'guest.py','exec'),ns)
 result=ns['dispatch'](json.loads(raw),src)
 print(json.dumps(dict(start=start,end=now(),result=result,codec=codec),separators=(',',':')))
except BaseException as e:
 print(json.dumps(dict(codec=codec,refused=type(e).__name__,places=[(x.name,x.lineno) for x in traceback.extract_tb(e.__traceback__)[-5:]],idle=getattr(e,'idle_observation',None))))
""" % (inspect.getsource(unpack), receipt, blob, raw)).encode()
    assert len(payload) < 60000, "wire limit"
    return payload, receipt


def response(output, receipt, length, before, after):
    assert output.returncode == 0 and not output.stderr, "SSH"
    data = json.loads(output.stdout)
    assert data["exited"] == 1 and data["exitcode"] == 0
    assert not any(data.get(k) for k in ("out-truncated","err-truncated","err-data"))
    row = json.loads(data["out-data"])
    assert row["codec"] == receipt
    row.update(sent_boot=before, received_boot=after, wire_bytes=length)
    return row


def observed(row, limit=21):
    """Bound time outside the guest without comparing calendar timestamps."""
    start, end = row["start"], row["end"]
    elapsed = row["received_boot"] - row["sent_boot"]
    inside = end[2]-start[2]
    assert 0 < inside < limit*NS and 0 < elapsed < (limit+4)*NS
    assert abs(end[1]-start[1]-inside) < 20_000_000
    assert abs(end[0]-start[0]-inside/NS) < .1
    assert -20_000_000 < elapsed-inside < 2*NS, "gap in exchange"


def connection(root):
    src = root/"siterestore2-owner/link.py"
    assert src.resolve() == src
    raw = src.read_bytes()
    assert sha256(raw).hexdigest() == "76dd0e235750f071edf90e5a1ec51937ddb54319f1fc572b33e7b451c64e1272"
    scope = {}
    exec(compile(raw,"verified-link","exec"),scope)
    ssh = scope["SSH"]
    assert ssh[0] == "ssh" and all(x in ssh for x in ("BatchMode=yes","StrictHostKeyChecking=yes","UpdateHostKeys=no"))
    old = (root/"tcpack14/operator.py").read_text()
    vm, = re.findall(r"qm guest exec ([0-9]+) --timeout 21 --pass-stdin 1",old)
    return [*ssh,f"qm guest exec {vm} --timeout 21 --pass-stdin 1 -- /usr/bin/python3 -IB -"]


def exchange(cmd, archive, args, guard, record, send_check):
    payload, codec = body(archive,args)
    send_check(clock())
    limit = {"smoke":48, "resources":78}.get(args["op"],21)
    if limit != 21:
        cmd = [*cmd[:-1], cmd[-1].replace("--timeout 21 ", f"--timeout {limit} ")]
    before = clock()
    # While the guest waits for T.clear keep checking revocation. No waiter
    # can initiate another stage. Retain the last answer even after recall.
    pool = ThreadPoolExecutor(max_workers=1)
    try:
        future = pool.submit(subprocess.run,cmd,input=payload,capture_output=True,timeout=limit+6)
        while not wait([future], timeout=.25).done:
            guard()
        row = response(future.result(), codec, len(payload), before, clock())
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
    record(row)
    if "refused" in row:
        raise RuntimeError(("guest refused",args["op"],row["refused"],row["places"]))
    if args["op"] not in ("status","cancel"):
        observed(row,limit)
        guard()
    return row
