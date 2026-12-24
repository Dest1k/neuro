# SPDX-License-Identifier: MIT
"""Fixed readback at the single B resume observation.

The operator's archived rules and matcher remain authoritative. The helper
takes no arguments. Only the ten decimal cgroup identifiers are translated.
"""
from hashlib import sha256
from inspect import getsource
from pathlib import Path
from textwrap import indent

from tools.experiments.gb202.window238 import idmap_cost, render276
from tools.experiments.gb202.window238.observe252 import _once

READER = "f6a1ec230963d42e0921d2f0b3b713f4f70827259734832fc62992782ee348a3"
MATCHERS = {
    "A": "57d8bb332cb86f606533af18d7ee75ed7b0e7917220e84c765a8f32a5bffa545",
    "B": "b9600960ed63c414d1231dff0f4bde83e66515a1fe35021ed7024303f6a9f54f",
}


def _read278(kit, source, tag):
    # The offline builder inserts only the reviewed mapping functions here.
    # Their dependencies are already part of the isolated worker module.
    if tag != "solmaintbase19" or not source.startswith("create table ip solmaintbase19\n"):
        raise ValueError("unexpected maintenance table")
    expected = _expected(source)
    if len(set(expected)) != 5 or expected[:5] != expected[5:]:
        raise ValueError("unexpected maintenance shape")
    with ExitStack() as stack:
        before = _snapshot(expected, stack)
        fd = os.open(kit / "check278", os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW | os.O_NONBLOCK)
        reader = stack.enter_context(os.fdopen(fd, "rb"))
        meta = os.fstat(fd)
        if ((meta.st_mode, meta.st_uid, meta.st_nlink, meta.st_size) != (0o100700, 0, 1, SIZE278)
                or hashlib.sha256(reader.read()).hexdigest() != SHA278):
            raise ValueError("changed readback helper")
        child = subprocess.run(["/proc/self/fd/" + str(fd)], pass_fds=(fd,),
                               stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE, timeout=0.180,
                               env={"LC_ALL": "C", "PATH": "/usr/sbin:/usr/bin"})
        if child.returncode or child.stderr or not 0 < len(child.stdout) <= 65536:
            raise ValueError("readback failed")
        after = _snapshot(expected, stack)
        return _translate(child.stdout.decode("ascii").strip(), expected, before, after)


def worker(source, reader):
    if (sha256(reader).hexdigest() != READER or "_read278" in source
            or source.count("class Worker:") != 1):
        raise ValueError("unexpected worker or reader")
    for module, pin in (
        (idmap_cost, "c5d716406e84658675e392fdaeba81bea3de8013daf1c74464f708f2ef38326d"),
        (render276, "093012ec971f2c0366510deb1fb285c0f08b264309ac2b63c7a2b5c6d49f4d56"),
    ):
        if sha256(Path(module.__file__).read_bytes()).hexdigest() != pin:
            raise ValueError("unexpected mapping implementation")
    parts = [f"SHA278, SIZE278 = {READER!r}, {len(reader)}",
             f"NAME = re.compile({render276.NAME.pattern!r})",
             f"NUM = re.compile({render276.NUM.pattern!r})",
             f"ROOT = {render276.ROOT!r}"]
    for fn in (idmap_cost._valid_name, idmap_cost.align_ids, render276._expected,
               render276._snapshot, render276._translate):
        parts.append(getsource(fn))
    head, body = getsource(_read278).split("\n", 1)
    source = _once(source, "class Worker:\n",
                   "class Worker:\n    def read278(self, source, tag):\n"
                   "        return _read278(self.kit, source, tag)\n\n")
    result = source + "\n\n" + head + "\n" + indent("\n".join(parts), "    ") + "\n" + body
    compile(result, "<worker278>", "exec")
    return result


def job(source, matcher, leg):
    if (sha256(matcher).hexdigest() != MATCHERS.get(leg) or source.count("tag='solmaintbase19'") != 1
            or leg not in ("A", "B")
            or source.count("assert worker.resume(fresh26) is True") != int(leg == "B")):
        raise ValueError("unexpected reader contract")
    anchor = "            worker.resume265['isolation_start']=time.perf_counter_ns()\n"
    end = "            fresh88['isolation_end']=bt()"
    guard = ("            fresh88['isolation_listed']=bt()\n"
             "            match(full_rules,r,min_remaining_ms=max(1,(left58(EARLY58['alarm'])"
             "+4_750_000_000+999999)//1000000),version='1.0.9')")
    before = anchor + "            r=text(nft,'list','table','ip',tag)\n" + guard + "\n" + end
    after = (anchor + "            r=worker.read278(full_rules,tag)\n"
             + guard.replace("            match(", "            assert match(")
             + " is True\n" + end)
    return _once(source, before, after)
