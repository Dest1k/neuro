# SPDX-License-Identifier: MIT
"""Offline PAIR342 builder. No submission, placement, grant or script execution."""
import hashlib
from inspect import getsource
from pathlib import Path

from tools.experiments.gb202.window238 import interval348, session

TEMPLATE = "8107c32e358e02a0b8d30b467d7bda93e60c83a6816f087c5bf5b75f71996764"
B342 = "16dd691dfa4987e54830f1d47d2ad403b64c3a6fdf774d1cd3ef0dd07aa99528"


def template():
    text = Path(__file__).with_name("thermal351.inc").read_bytes()
    if hashlib.sha256(text).hexdigest() != TEMPLATE:
        raise ValueError("unexpected thermal code")
    return text.decode("ascii")


def _code351(original, cfg, bound, fragment):
    """The two independent sources of device order must agree before rendering."""
    import hashlib
    import re
    head, sep, body = original.partition("\n")
    if (not __debug__ or not sep or head != "target="+repr((cfg["boot"], cfg["instance"]))
            or hashlib.sha256(body.encode()).hexdigest() !=
            "915f432a3e6f463ba5cf7f04ce44879fd7ceb1ee18062d056e092a400d70ff09"):
        raise ValueError("unrecognized final calendar")
    pins = cfg["physical_uuids"]
    if (type(pins) is not list or pins != bound or len(pins) != 4
            or not all(type(pin) is str and re.fullmatch(
                r"GPU-[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}", pin) for pin in pins)
            or len(set(pin.lower() for pin in pins)) != 4):
        raise ValueError("invalid physical order")
    if (hashlib.sha256(fragment.encode()).hexdigest() !=
            "8107c32e358e02a0b8d30b467d7bda93e60c83a6816f087c5bf5b75f71996764"
            or fragment.count("__BOUND_UUIDS__") != 1):
        raise ValueError("invalid thermal template")
    addition = fragment.replace("__BOUND_UUIDS__", repr(tuple(pins)))
    prefix, _, output = original.rpartition("print(json.dumps(")
    if not prefix.endswith("end=time.clock_gettime_ns(time.CLOCK_BOOTTIME)\nidentify()\n"):
        raise ValueError("unexpected observation boundary")
    return prefix + addition + "print(json.dumps(" + output.replace(
        "rows=rows)", "rows=rows,thermal351=thermal351)", 1)


def _check351(calendar, cfg, elapsed_ns):
    """Reject missing or inconsistent evidence. Success confers no authority."""
    def need(ok):
        if not ok:
            raise ValueError("invalid final calendar evidence")

    def exact(obj, names):
        need(type(obj) is dict and obj.keys() == set(names.split()))

    def integer(x):
        return type(x) is int

    exact(calendar, "boot instance begin end lower upper rows thermal351")
    need((calendar["boot"], calendar["instance"]) == (cfg["boot"], cfg["instance"]))
    need(type(calendar["rows"]) is list and calendar["rows"])
    need(integer(elapsed_ns) and 0 < elapsed_ns < 8_000_000_000)
    probe = calendar["thermal351"]
    exact(probe, "begin end codes cards errors identity_ok complete stock_ok")
    a, b, low, high = (calendar[n] for n in ("begin", "end", "lower", "upper"))
    start, finish = probe["begin"], probe["end"]
    need(all(integer(v) for v in (a, b, low, high, start, finish)))
    need(0 < a < b <= start < finish < a + 5_000_000_000)
    need(0 < low < high < low + 5_000_000_000 and abs((high-low)-(b-a)) < 20_000_000)
    need(probe["identity_ok"] is probe["complete"] is probe["stock_ok"] is True)
    need(probe["errors"] == [])
    names = (["nvmlInit_v2", "nvmlDeviceGetCount_v2"]
             + ["nvmlDeviceGetHandleByIndex_v2", "nvmlDeviceGetUUID",
                "nvmlDeviceGetTemperature", "nvmlDeviceGetCurrentClocksThrottleReasons"] * 4
             + ["nvmlShutdown"])
    codes = probe["codes"]
    need(type(codes) is list and len(codes) == len(names))
    for pair, name in zip(codes, names):
        need(type(pair) is list and len(pair) == 2 and pair[0] == name)
        need(integer(pair[1]) and pair[1] == 0)
    cards = probe["cards"]
    need(type(cards) is list and len(cards) == 4)
    for index, card in enumerate(cards):
        exact(card, "index bound celsius thermal")
        need(integer(card["index"]) and card["index"] == index and card["bound"] is True)
        need(integer(card["celsius"]) and 0 < card["celsius"] <= 90)
        need(integer(card["thermal"]) and card["thermal"] == 0)


def adapt(source, leg, operator):
    """Transform a pinned local copy and compile the inner builder without running it."""
    session._pin(operator, session.OPERATOR_SHA256)
    if leg == "A":
        source = interval348.adapt(source)
    elif leg == "B":
        session._pin(source, B342)
    else:
        raise ValueError("unknown leg")
    # Keep the five-node builder reproducible by session._assemble_verified.
    submit = " calendar=submit('calendar',code,8)"
    check = " if hits:raise RuntimeError('calendar conflict')"
    edits = (
        (" code=ctl['calendar_code'](b.cfg)",
         " code=_code351(ctl['calendar_code'](b.cfg),b.cfg,physical_uuids(b.cfg),_thermal351)"),
        (submit, " before351=stamp()\n" + submit + "\n elapsed351=stamp()-before351"),
        (check, check + "\n _check351(calendar,b.cfg,elapsed351)"),
    )
    anchor = "for _before238,_after238 in "
    original = session._assemble_verified(source, operator)
    updated = session._once(source, anchor, anchor + repr(edits) + " + ")
    definitions = ("_thermal351=" + repr(template()) + "\n"
                   + getsource(_code351) + "\n" + getsource(_check351) + "\n")
    updated = session._once(updated, "\nexec(start_src)\n", "\n" + definitions + "exec(start_src)\n")
    for old, new in edits:
        original = session._once(original, old, new)
    if session._assemble_verified(updated, operator) != original:
        raise ValueError("unexpected effect outside the final calendar")
    compile(updated, "<calendar351-session>", "exec")
    compile(original, "<calendar351-builder>", "exec")
    return updated
