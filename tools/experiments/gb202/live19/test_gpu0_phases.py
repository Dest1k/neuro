"""Offline transcript only. No transport, clocks, miner or GPU grant."""
import hashlib
from pathlib import Path
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch

here = Path(__file__).resolve().parent
sys.path[:0] = [str(here), str(here.parent / "isolate64"), str(here.parents[2])]


def offline(event, args):
    if event.startswith("socket.") or event in ("subprocess.Popen", "os.system"):
        raise RuntimeError("offline only")


if __name__ == "__main__":
    sys.addaudithook(offline)
import client_hold
import gpu0_bridge as bridge
from window_budget import ARCHIVE
from control_witness import ControlWitness
from fleet_drain import _commands, _record_bytes
from inference_control import RequestGate, Policy

GEN = "c"*32
OFFSET = 10_000
LEASE = (1, 120_000_000_000)
FINAL_FAULTS = ("check_ttl", "check_budget", "check_revoke", "check_failed_gate",
                "check_frame", "check_mutation")


def require(ok):
    if not ok:
        raise ValueError("unverified synthetic phase")


def replay(fault=None):
    """Deterministic local transcript. BOOTTIME = fixture perf clock + OFFSET."""
    frames = []
    def frame(seq, at, duty, epoch):
        frames.append(dict(start_ns=at, end_ns=at+1, writes={"0":[at,at+1]},
                           sequences={"0":seq}, duty=[duty], epoch=epoch))
    frame(2, 30, 1000, 0)
    def publish(action, epoch, sample):
        frame(3, 100, action.permille, epoch)
    gate = RequestGate(publish, Policy(), clock=lambda:99)
    gen = "d"*32 if fault=="generation" else GEN
    ack = f"NDRAIN2 3 102 40 42 50 103 61440 {gen}\n".encode()
    raw = b"NRESUME1 2 50 40 0\n"+ack
    def wait(timeout, seq, reads, *, return_when_ready):
        require(timeout>0 and return_when_ready and seq=={"0":3})
        if fault!="missing":
            reads["0"] = dict(read_ns=104, end_offset=len(raw),
                              line_sha256=hashlib.sha256(ack).hexdigest())
    observer = SimpleNamespace(arm=lambda:None, wait=wait)
    checks = 0
    elapsed = 0

    def check():
        nonlocal checks, elapsed
        checks += 1
        require(checks == 1)
        if fault == "initial_copy":
            frames[-1] = dict(frames[-1])
        if fault == "initial_mutation":
            frames[-1]["sequences"]["0"] += 1
        if fault == "check_ttl":
            elapsed = client_hold._NIF1_TTL_NS
        if fault == "check_budget":
            elapsed = 100_000_000
        if fault == "check_revoke":
            return False
        if fault == "check_failed_gate":
            gate.failed = True
        if fault == "check_frame":
            frame(4, 107, 0, frames[-1]["epoch"])
        if fault == "check_mutation":
            frames[-1]["start_ns"] += 1
        return fault != "revoked"

    confirm = bridge.After100(client_hold.hold_for_body, gate, observer, frames,
                             {"0":None}, {"0":GEN}, check)
    row = dict(generation=GEN,pid=42,revision=5,admitted=541,completed=539,
               unknown=2,active=0,pending=0,refused=2,interval=list(LEASE))
    def sample(t):
        return dict(row,at=OFFSET+t),OFFSET+t-1,OFFSET+t+1
    ctl = ControlWitness(42, GEN, LEASE, *sample(10), max_lease_ns=ARCHIVE.max_lease_ns)
    ctl.observe(*sample(20), event="headers")
    row.update(admitted=542,active=1)
    # Time spent inside the last operator check must count towards both limits.
    perf = iter([94, 96, 109])
    bt = iter([OFFSET+95, OFFSET+110])
    clock = SimpleNamespace(perf_counter_ns=lambda:next(perf) + elapsed)
    with patch.object(bridge, "boot", side_effect=lambda:next(bt) + elapsed), \
         patch.object(bridge, "time", clock), \
         patch.object(client_hold,"perf_counter_ns",return_value=105), \
         patch.object(client_hold,"_read_output",return_value=raw):
        until = OFFSET + (125_000_000 if fault == "check_budget" else 2_000_000_000)
        try:
            require(confirm(OFFSET+90, until) is True)
        except (RuntimeError, TimeoutError):
            if fault in FINAL_FAULTS:
                require(checks == 1 and confirm.used)
                require(all(command["duty"] == [0] for command in frames[1:]))
                require("confirmed_boot_ns" not in confirm.trace)
            raise
    require(checks == 1)
    read = confirm.reads["0"]
    require(confirm.current(120, OFFSET+120))
    require(read["done_ns"] <= read["ack_ns"] <= read["read_ns"] < confirm.trace["confirmed_perf_ns"])
    require(len(frames)==2 and frames[-1]["duty"]==[0])
    ctl.observe(*sample(120),event="body",proof=True)
    report = dict(ok=True,error_free=True,digest_match=True,http_status=200,
                  prompt_tokens=371,completion_tokens=64,body_ns=OFFSET+130,
                  headers_ns=OFFSET+140,content_first_ns=OFFSET+150,done_ns=OFFSET+160,
                  body_end_ns=OFFSET+170,eof_ns=OFFSET+180,finish_ns=OFFSET+190)
    if fault=="tail":
        report["body_end_ns"]=report["eof_ns"]
    if fault=="digest":
        report["digest_match"]=False
    exit_ns=OFFSET+200
    require(report["done_ns"] < report["body_end_ns"] < report["eof_ns"])
    require(report["finish_ns"] < exit_ns and fault!="exit")
    row.update(active=0,completed=540)
    if fault=="unknown":
        row.update(unknown=3,completed=539)
    if fault=="pending":
        row.update(pending=1)
    ctl.observe(*sample(210),event="delivered",proof=report)
    ctl.observe(*sample(220),event="settled",proof=fault not in ("busy","ledger"))
    gate.end(confirm.ticket)
    require(not gate.failed and len(frames)==2 and frames[-1]["duty"]==[0])
    fresh = 210 if fault=="stale" else 230
    require(fault!="no_grant" and fresh>220 and fresh<240<fresh+client_hold._NIF1_TTL_NS)
    frame(4,240,1000,confirm.ticket.epoch)
    prev=0 if fault=="wrong_tail" else 50
    if fault!="missing_resume":
        raw+=f"NRESUME1 4 260 250 {prev}\n".encode()
    events,counts=_record_bytes(raw,_commands(frames,0,"0"),generation=GEN)
    require(4 in events and events[4][2]==read["done_ns"] and events[4][1]>=240)
    return read["ack_ns"],read["read_ns"],events[4][0],counts[3]


class Phases(unittest.TestCase):
    def test_delivery_before_fresh_resume(self):
        self.assertEqual(replay(),(103,104,260,61440))

    def test_original_frame_through_first_check(self):
        for fault in ("initial_copy", "initial_mutation"):
            with self.subTest(fault=fault), self.assertRaisesRegex(TimeoutError, "stale request HOLD"):
                replay(fault)

    def test_final_operator_check(self):
        for fault in FINAL_FAULTS:
            if fault == "check_revoke":
                failure = RuntimeError, "operator check failed"
            elif fault in ("check_ttl", "check_budget"):
                failure = RuntimeError, "unverified HOLD"
            else:
                failure = TimeoutError, "stale request HOLD"
            with self.subTest(fault=fault), self.assertRaisesRegex(*failure):
                replay(fault)

    def test_failures(self):
        for fault in ("generation","missing","revoked","tail","digest","exit","unknown",
                      "pending","busy","ledger","stale","no_grant","wrong_tail","missing_resume"):
            with self.subTest(fault=fault), self.assertRaises((ValueError,RuntimeError,TimeoutError)):
                replay(fault)


if __name__=="__main__":
    unittest.main()
