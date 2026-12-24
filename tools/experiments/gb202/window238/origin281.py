# SPDX-License-Identifier: MIT
"""Bind a new independent B53 and its A44 control to the sealed A43 return.

The earlier negative certificate stays unknown. Only the two saved client
reports and the admission counters can establish the pre-body boundary.
No operation, scheduling, transport or gateway access in this module.
"""
from inspect import getsource
from pathlib import PurePosixPath
import re

from tools.experiments.gb202.window238 import prepare259, session


ORIGIN = "e13cdc7ffc198055936857bd26a6ab88ea815645ee910831457f4786186b73c9"
_SHAPE = {
    "A": "8f07467481f13843e6f11b4604ddfb0d4eee7b33cf117404537d9ffe3f5695be",
    "B": "95e22ebe447b4b291acba7f6a049a770cada176f22f633ab4d08acfeaa707715",
}


def _prebody281(aborted, close, recovery, records):
    """Check immutable evidence for this one spent control. Never infer delivery."""
    def need(cond):
        if not cond:
            raise ValueError("unverified A43 pre-body boundary")

    for item in (aborted, close):
        need(item["leg"] == "A" and item["delivery_unknown"] is True)
        need(item["model_requests"] is item["delivery"] is None)
        need(type(item["confirmed_exits"]) is int and item["confirmed_exits"] == 0)
        need(item["hardware_trial"] is item["comparison_eligible"] is False)
    need(close["spent"] is close["service_verified"] is close["slot_released"] is True)
    need(close["grant"] is False and not close.get("no_window"))
    need(aborted["mode"] == "parallel" and aborted["pair_ref"] == "b52")
    need(aborted["success"] is aborted["aborted_no_request"] is aborted["worker_created"] is False)
    need(aborted["return_ok"] is True and aborted["observer_failed"] is False)
    need(len(aborted["clients"]) == 2)
    for client in aborted["clients"]:
        need(client["status"] == "fault" and client["before_body"] is client["confirmed"] is False)
    need(all(recovery[k] is True for k in ("ok", "released", "missing", "protections", "independent")))
    need(recovery["final"] == close["final_gateway"] and recovery["final"]["open"] is True)
    need(recovery["http"] == [200, 200, 401])
    restored = records["restored"]
    need(restored["http"] == recovery["http"] and restored["stock_contexts"] == 4)
    need(aborted["gateway"] == restored["gate"])
    for name in ("guard-result", "guard-post"):
        guard = records[name]
        need(guard["outcome"] == "observed" and guard["verifier_lost"] is False)
    # Use the first open snapshot. Later public requests change the counters.
    a, b = records["baseline"]["row"], restored["before"]
    need(records["baseline"]["kraken"] is False)
    for row in (a, b):
        need(all(type(row[k]) is int and row[k] >= 0 for k in (
            "at", "revision", "admitted", "completed", "unknown", "refused", "active", "pending")))
        need(row["active"] == row["pending"] == 0)
        need(row["admitted"] == row["completed"] + row["unknown"])
    need(all(a[k] == b[k] for k in ("pid", "generation", "admitted", "completed", "unknown")))
    need(b["refused"] == a["refused"] + 2 and b["revision"] == a["revision"] + 1)
    need(b["interval"] is None and a["interval"][0] <= a["at"] < b["at"] < a["interval"][1])
    need({k for k in records if k.startswith(("before-body", "client-"))}
         == {"client-1-fault", "client-2-fault"})
    plan = records["spent"]["clients"]
    need(len(plan) == 2 and plan[0]["rid"] != plan[1]["rid"])
    for i, entry in enumerate(plan, 1):
        fault = records[f"client-{i}-fault"]
        need(fault["rid"] == entry["rid"])
        report = fault["report"]
        # The exact fault schema excludes interim, body and sent timestamps.
        need(set(report) == {"ok", "error_free", "request_id_mode", "chunk_ns",
                             "start_ns", "headers_sent_ns", "finish_ns", "error"})
        need(report["ok"] is report["error_free"] is False and report["error"] == "line_too_large")
        need(report["request_id_mode"] == "json_sse" and report["chunk_ns"] == [])
        need(all(type(report[k]) is int for k in ("start_ns", "headers_sent_ns", "finish_ns")))
        need(a["at"] < report["start_ns"] < report["headers_sent_ns"] < report["finish_ns"] < b["at"])


_B53 = """ assert last==p/'a43' and ref is None and name=='b53'
 aborted=_pair_read(last)
 close=get(last/'closed.json')
 assert close['proof']==sha(last/'prelaunch-evidence.json')=='4516ed99af8576b36a66d4387fe463fd4551da79fede21a7782465dfd895e354'
 assert aborted['pair_ref']=='b52' and aborted['pair_proof']==sha(p/'b52/success-evidence.json')
 binding=get(last/'binding.json')
 assert binding['config_origin']==sha(p/'b52/retire/verify.json')
 _pair_link(last,binding,p/'b52')
 intent=last/'retire/slot.intent.json'
 slot281=get(last/'retire/slot.closed.json')
 assert sha(intent)==slot281['intent'] and slot281['remaining']==0
 assert slot281['service_available'] and slot281['slot_released']
 config_origin=sha(last/'retire/verify.json')
 assert config_origin==origin259==get(intent)['return_check']
 recovery=get(last/'retire/verify.json')['data']
 archive281=last/'preserved'
 names281={'baseline','restored','spent','guard-post','guard-result','client-1-fault','client-2-fault'}
 assert {f.name for f in archive281.iterdir() if f.name.startswith(('before-body','client-'))}=={'client-1-fault.json','client-2-fault.json'}
 assert sha(archive281/'client.py')=='7011f4031159ccc8150ce6b69e4edc0d41c32f0fe8c224c2b97cc6edae4ab5d6'
 records281={n:get(archive281/(n+'.json')) for n in names281}
 _prebody281(aborted,close,recovery,records281)
 fresh=cfg_new(last)
 previous=verified=restored=pair_proof=None
"""


def _check(source, leg):
    if type(source) is not str or type(leg) is not str or leg not in _SHAPE:
        raise ValueError("expected a sealed session for A or B")
    line, = (s for s in source.splitlines() if s.startswith("v81=P("))
    match = re.fullmatch(r"v81=P\('(/[^'\\]+)'\)", line)
    if not match:
        raise ValueError("invalid kit binding")
    path = PurePosixPath(match[1])
    if (path.name != leg or ".." in path.parts or str(path) != match[1]
            or path.parent.name in ("astra-scale26-pair266", "astra-scale26-pair278")):
        raise ValueError("wrong or spent kit")
    shape = session._once(source, line, "v81=P(#")
    shape = session._once(shape, f" origin259={ORIGIN!r}", " origin259=#")
    for key in (" assert sha(builder)==", " assert bind['leg']=='B' and sha(f/'release/worker25.py')=="):
        line, = (s for s in shape.splitlines() if s.startswith(key))
        if not re.fullmatch("'[0-9a-f]{64}'", line[len(key):]):
            raise ValueError("invalid build pin")
        shape = session._once(shape, line, key + "#")
    session._pin(shape, _SHAPE[leg])


def adapt(source: str, leg: str) -> str:
    """Apply after next278 and B package278, before binding the new CONTROL."""
    _check(source, leg)
    before, after = (("b52", "B", None), ("b53", "B", None)) if leg == "B" else (
        ("a43", "A", "b52"), ("a44", "A", "b53"))
    text = session._once(source, f"assert (name,leg,ref)=={before!r}", f"assert (name,leg,ref)=={after!r}")
    text = session._once(text, f"def run(name):\n assert name=={before[0]!r}",
                         f"def run(name):\n assert name=={after[0]!r}")
    if leg == "B":
        anchor = "def prepare(name,leg,ref=None):"
        text = session._once(text, anchor, getsource(_prebody281) + "\n" + anchor)
        text = session._once(text, "def deliver(name):\n assert name=='b52'",
                             "def deliver(name):\n assert name=='b53'")
        old = session._once(prepare259._B51,
                            "assert last==p/'b50' and ref is None and name=='b51'",
                            "assert last==p/'b51' and ref is None and name=='b52'")
        text = session._once(text, old, _B53)
    else:
        text = session._once(text, " assert ref=='b52' and name=='a43'\n",
                             " assert ref=='b53' and name=='a44'\n")
    prior = " assert generation!=get(p/'b51/binding.json')['generation']\n"
    text = session._once(text, prior, prior + " assert generation!=get(p/'b52/binding.json')['generation']\n"
                                         + " assert generation!=get(p/'a43/binding.json')['generation']\n")
    compile(text, "<origin281>", "exec", dont_inherit=True)
    return text
