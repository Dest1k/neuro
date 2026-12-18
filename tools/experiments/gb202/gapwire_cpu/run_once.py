"""One fixed CPU scenario. Do not retry a partially recorded directory."""

import hashlib
import json
import os
import secrets
import signal
import subprocess
import sys
from contextlib import ExitStack
from pathlib import Path
from time import perf_counter_ns as now
from time import sleep

ROOT = Path(__file__).resolve().parent
REPO = ROOT.parents[3]
sys.path.insert(0, str(REPO / "tools"))
import drain_observation
from bench_resident_loopback import _idle
from inference_control import InferencePipe, Policy, RequestGate

assert __debug__ and sys.platform == "linux"
assert "Seccomp:\t2" in Path("/proc/self/status").read_text().splitlines()
assert (
    hashlib.sha256((ROOT.parent / "gapcover.py").read_bytes()).hexdigest()
    == "df7178548f2b1d7bc4b5a7d20335741fe8fa428d1f3665d1dbec34111e21b243"
)
for row in (ROOT / "BASE-SHA256SUMS").read_text().splitlines():
    digest, name = row.split()
    assert hashlib.sha256((REPO / name).read_bytes()).hexdigest() == digest

dst = Path(sys.argv[1]).resolve()
dst.mkdir(mode=0o700)
slots = [0, 1, 2, 3]
writers, children, paths, workers = {}, {}, {}, {}
frames, drains = [], []
report = {
    "scope": "synthetic CPU, no admission",
    "devices": slots,
    "workers": workers,
    "frames": frames,
    "drains": drains,
    "begin_ns": now(),
    "finished": False,
}
channels = ExitStack()


def check():
    if len(children) != 4 or any(p.poll() is not None for p in children.values()):
        raise RuntimeError("child unavailable")
    if gate.failed:
        raise RuntimeError("publication failed")


def publish(action, epoch, _sample):
    start = now()
    seq, writes = {}, {}
    for k, w in writers.items():
        before = now()
        seq[k] = w.send(action)
        writes[k] = [before, now()]
    frames.append(
        {
            "start_ns": start,
            "end_ns": now(),
            "reason": action.reason,
            "duty": [action.permille] * 4,
            "sequences": seq,
            "writes": writes,
            "epoch": epoch,
        }
    )


def tick():
    check()
    decision = gate.observe(_idle, raise_on_error=True)
    check()
    return decision.permille


def until_idle():
    for _ in range(12):
        if tick() == 1000:
            return
        sleep(0.060)
    raise RuntimeError("no positive idle grant")


def request(observer):
    check()
    observer.arm()
    (ticket,) = gate.arrive()
    check()
    frame = frames[-1]
    assert frame["reason"] == "request" and frame["epoch"] == ticket.epoch
    row = {
        "epoch": ticket.epoch,
        "request_in_ns": ticket.request_in_ns,
        "sequences": frame["sequences"],
        "reads": {},
    }
    drains.append(row)
    gate.payload(ticket)
    # A single fixed request interval shared by all observers, independent of how many ACKs arrive.
    row["observe_begin_ns"] = now()
    observer.wait(0.080, row["sequences"], row["reads"])
    row["observe_end_ns"] = now()
    row["end_begin_ns"] = now()
    gate.end(ticket)
    row["request_end_ns"] = now()
    check()
    assert set(row["reads"]) == set(children), "incomplete observation"


def timeout(*_):
    raise TimeoutError("bounded CPU capture")


signal.signal(signal.SIGALRM, timeout)
signal.alarm(5)
try:
    for slot in slots:
        k = str(slot)
        d = dst / k
        d.mkdir(mode=0o700)
        paths[k] = d / "output"
        generation = secrets.token_hex(16)
        with paths[k].open("xb", buffering=0) as out, (d / "stderr").open("xb") as err:
            w = writers[k] = channels.enter_context(InferencePipe().owned())
            assert w.sequence == 1
            p = children[k] = subprocess.Popen(
                [
                    sys.executable,
                    "-IBS",
                    "-Werror",
                    str(ROOT / "child.py"),
                    k,
                    generation,
                ],
                cwd=d,
                stdin=w.reader,
                stdout=out,
                stderr=err,
                close_fds=True,
            )
            w.child_started()
            workers[k] = {"pid": p.pid, "generation": generation}
    gate = RequestGate(publish, Policy(), decode=False, clock=now)
    with drain_observation.observe(paths) as observer:
        until_idle()  # native idle-check and warm grant before any request
        sleep(0.065)
        for k, path in paths.items():
            assert b"NRESUME1 " in path.read_bytes(), "missing warmup"
        for polls in (2, 3):
            request(observer)
            for _ in range(polls):
                assert tick() == 0
                sleep(0.060)
        request(observer)
        until_idle()
        sleep(0.065)
        request(observer)  # real fourth arrival, not a shutdown message
        for _ in range(2):
            assert tick() == 0
            sleep(0.050)
        check()
        report["lengths"] = {k: p.stat().st_size for k, p in paths.items()}
        report["through_ns"] = now()
        assert all(w.active for w in writers.values())
    report["finished"] = True
finally:
    signal.alarm(0)
    report["pipe_shutdown_ns"] = now()
    channels.close()
    report["pipes_closed_ns"] = now()
    for k, p in children.items():
        rec = workers.setdefault(k, {"pid": p.pid})
        rec["forced"] = False
        try:
            p.wait(timeout=1)
        except subprocess.TimeoutExpired:
            rec["forced"] = True
            p.kill()
            p.wait(timeout=1)
        rec.update(exit=p.returncode, wait_ns=now(), reaped=False)
        try:
            os.waitpid(p.pid, os.WNOHANG)
        except ChildProcessError:
            rec["reaped"] = True
        rec["sha256"] = hashlib.sha256(paths[k].read_bytes()).hexdigest()
    report["closed"] = all(not w.active for w in writers.values())
    with (dst / "group.json").open("x") as f:
        json.dump(report, f, indent=2, sort_keys=True)
        f.write("\n")
assert report["closed"] and len(workers) == 4
assert all(w["exit"] == 0 and w["reaped"] and not w["forced"] for w in workers.values())
print(
    "One group,",
    len(frames),
    "publications,",
    sum(len(r["reads"]) for r in drains),
    "full reads, 4 exits 0/reaped",
)
