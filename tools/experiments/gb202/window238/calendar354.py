# SPDX-License-Identifier: MIT
"""Offline B-side calendar adapter. Produces source and verifies local evidence only."""
from functools import partial
import re

from tools.experiments.gb202.window238 import calendar351, session, unissued354 as u

ACCESS = "1d59d2aefc7e5c09464b4a576dd20e282d1c1b9b48d38fdf35ef9bd50c156932"
COUNTERS = ("revision", "unknown", "admitted", "completed", "refused", "at")
FIELDS = "boot instance begin end lower upper rows thermal351".split()


def exact(row, fields):
    u.need(type(row) is dict and row.keys() == set(fields), "unexpected evidence fields")


def basis(cfg, site):
    """Use the verified bundle's latest open sample and the delivery plan's identity."""
    last = cfg["last_seen"]
    u.need(all(cfg[k] == site[k] for k in ("boot", "instance", "PROXY", "APPGEN"))
           and u.uint(cfg["PROXY"]) and cfg["PROXY"] > 1 and re.fullmatch("[a-f0-9]{32}", cfg["APPGEN"])
           and (last["pid"], last["generation"]) == (cfg["PROXY"], cfg["APPGEN"])
           and last["interval"] is None and last["open"] is True, "gateway identity")
    floor = {k: last[k] for k in COUNTERS}
    u.need(all(map(u.uint, floor.values())) and floor["at"] > 0
           and floor["revision"] == cfg["floor"]["revision"] == site["revision"]
           and floor["admitted"] >= floor["completed"] + floor["unknown"], "gateway baseline")
    return floor


def access_reader(diagnostic):
    """Retain only the generic helper. Keep gateway addressing in the private kit."""
    u.need(type(diagnostic) is bytes and u.sha(diagnostic) ==
           "ec2f2f077441de6d45ef9a61539b70b3a9c43dd0687d0a64fe6bd5a162dfc734", "unknown diagnostic")
    start = diagnostic.index(b"import socket,struct")
    fragment = diagnostic[start:diagnostic.index(b"begin=time.clock_gettime_ns(time.CLOCK_BOOTTIME)", start)]
    u.need(u.sha(fragment) == ACCESS, "unexpected access reader")
    return fragment


def render(original, cfg, bound, site, fragment):
    """Rebuild the diagnostic reader with the fresh binding, never a stored observation."""
    source = calendar351._code351(original, cfg, bound, calendar351.template())
    u.need(u.sha(fragment) == ACCESS, "changed access reader")
    inputs = (cfg["PROXY"], cfg["APPGEN"], basis(cfg, site))
    marker = "\nidentify()\nbegin=time.clock_gettime_ns(time.CLOCK_BOOTTIME)"
    source = session._once(source, marker, "\nproxy,gen,floor=" + repr(inputs) + "\n"
                           + fragment.decode("ascii") + marker.split("\n")[-1])
    end = "print(json.dumps(dict(boot=target[0]"
    source = session._once(source, end, "last=None\ntry:\n    last=access(first)\nexcept Exception:\n    pass\n" + end)
    source = session._once(source, "thermal351=thermal351)", "thermal351=thermal351,first=first,last=last,grant=False)")
    compile(source, "<calendar354-read-only>", "exec")
    return source.encode("ascii")


def classify(cfg, site, diagnosis, data, check):
    """Distinguish a complete refusal from loss of evidence before selecting a branch."""
    exact(check, ("conflicts", "program", "stamp", "elapsed_ns"))
    elapsed = check["elapsed_ns"]
    u.need(u.uint(elapsed) and 0 < elapsed < 8_000_000_000 and u.uint(check["stamp"])
           and check["stamp"] > 0, "missing or late operator timing")
    exact(data, [*FIELDS, "first", "last", "grant"])
    probe = data["thermal351"]
    exact(probe, "begin end codes cards errors identity_ok complete stock_ok".split())
    u.need(type(data["rows"]) is list and data["rows"] and type(probe["cards"]) is list, "empty calendar")
    for card in probe["cards"]:
        exact(card, ("index", "bound", "celsius", "thermal"))
    previous = basis(cfg, site)
    for record in (data["first"], data["last"]):
        exact(record, (*COUNTERS, "open", "read_ns"))
        u.need(all(u.uint(record[k]) for k in COUNTERS)
               and record["at"] > previous["at"] and record["unknown"] == previous["unknown"]
               and record["admitted"] >= record["completed"] + record["unknown"]
               and all(record[k] >= previous[k] for k in ("admitted", "completed", "refused")),
               "regressing or inconsistent gateway counts")
        previous = record
    reason = u.classify351(site, diagnosis, data, check)
    if reason == "pass":
        calendar351._check351({k: data[k] for k in FIELDS}, cfg, elapsed)
    return reason


def bind(folder, j, ledger, operator, plan, ctl, cfg, bound, guard, prior_ok, *, reader, target, worker_id):
    """The caller supplies the original authority checks, plan and trusted build constants."""
    u.need(ctl["bound"](cfg) == cfg["floor"], "unverified open baseline")
    code = render(ctl["calendar_code"](cfg), cfg, bound, plan.cfg, reader)
    decision = partial(classify, cfg, plan.cfg, ctl["diagnosis"])
    return u.Placement(folder, j, ledger, operator, plan, code, decision, guard, prior_ok,
                       target=target, worker_id=worker_id)


def record(track, fd, data, check):
    """The saved exchange and the caller's copy must agree before the unique transition."""
    path = track.f / "issue"
    stored = u.exchange(path, "calendar", track.calendar)
    u.need(u.wire(stored) == u.wire(data) and u.wire(u.get(path / "calendar-check.json")) == u.wire(check),
           "different calendar copies")
    reason = track.classify(stored, check)
    u.need(reason in ("stock", "timers", "pass"), "invalid decision")
    step = "issuing" if reason == "pass" else "refused"
    decision = track.advance(fd, step)
    u.need(decision["reason"] == reason, "decision changed")
    if step == "refused":
        raise RuntimeError("calendar refusal: " + reason)


def builder(source, operator):
    """Return only the inner function text for a pinned, non-deployable PAIR342 copy."""
    assembled = session._assemble_verified(calendar351.adapt(source, "B", operator), operator)
    edits = [
        ("def start_group(folder):", "def start_group(folder, track, fd, reader):"),
        (" code=_code351(ctl['calendar_code'](b.cfg),b.cfg,physical_uuids(b.cfg),_thermal351)",
         " assert bind['leg']=='B' and track.f==folder\n"
         " code=calendar354.render(ctl['calendar_code'](b.cfg),b.cfg,physical_uuids(b.cfg),track.plan.cfg,reader)\n"
         " assert code==track.calendar\n code=code.decode('ascii')\n track.advance(fd,'calendar')\n continuity()"),
        (" save(issue/'calendar-check.json',dict(conflicts=hits,program=bind['operation'],stamp=t))",
         " check354=dict(conflicts=hits,program=bind['operation'],stamp=t,elapsed_ns=elapsed351)\n"
         " save(issue/'calendar-check.json',check354)\n continuity()\n"
         " calendar354.record(track,fd,calendar,check354)"),
        (" _check351(calendar,b.cfg,elapsed351)",
         " _check351({k:calendar[k] for k in calendar354.FIELDS},b.cfg,elapsed351)"),
    ]
    for old, new in edits:
        assembled = session._once(assembled, old, new)
    compile(assembled, "<isolated-start-group>", "exec")
    return assembled
