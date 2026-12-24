# SPDX-License-Identifier: MIT
"""Plan consecutive control observations without extending maintenance.

The prior marker may already be gone while the gateway still retains its
original end. Sample only the guest clock. Recheck on the ordinary calendar
path before spending anything, even when the optional early read is skipped.
"""
from inspect import getsource

from tools.experiments.gb202.window238 import mandate259, session


def _expiry281(baseline, cfg):
    if (baseline["pid"] != cfg["PROXY"] or baseline["generation"] != cfg["APPGEN"]
            or baseline["revision"] + 1 != cfg["floor"]["revision"]):
        raise ValueError("unrelated control interval")
    span = baseline["interval"]
    if (type(span) is not list or len(span) != 2 or any(type(i) is not int for i in span)
            or not 0 < span[0] <= baseline["at"] < span[1]
            or baseline["at"] > cfg["floor"]["at"]):
        raise ValueError("invalid guest interval")
    return span[1]


def _remaining281(sample, cfg, expiry):
    if (sample["boot"], sample["instance"]) != (cfg["boot"], cfg["instance"]):
        raise ValueError("guest changed")
    lower, upper = sample["begin"], sample["end"]
    if (type(lower) is not int or type(upper) is not int or type(expiry) is not int
            or not 0 < cfg["last_seen"]["at"] <= lower < upper or upper-lower >= 5_000_000_000):
        raise ValueError("invalid guest clock")
    return max(0, expiry - upper)


def _prior281(last, cfg):
    certificate = _pair_read(last)
    if certificate["inventory"] != sha(last / "preserved.sha256"):
        raise ValueError("unverified prior inventory")
    # _pair_read verifies this entire inventory against the closed operation.
    if "preserved/baseline.json" not in {line[66:] for line in
            (last / "preserved.sha256").read_text().splitlines()}:
        raise ValueError("missing prior baseline")
    return _expiry281(get(last / "preserved/baseline.json")["row"], cfg)


def _open281(folder):
    # No guest restriction, reservation or lock is held during the one sleep.
    last = new_open()
    bind, ctl, bundle, _ = load_release(folder)
    if (bind["prior_ledger"] != sha(ledger) or bind["prior_operator"] != sha(op)
            or any((folder / k).exists() for k in ("issue", "issued.json", "intent.json"))):
        raise ValueError("unavailable operation")
    cfg = bundle.cfg
    expiry = _prior281(last, cfg)
    if cfg["last_seen"]["at"] < expiry:
        sample = submit26(folder, "interval281", ctl["calendar_code"](cfg), 8)
        remaining = _remaining281(sample, cfg, expiry)
        if remaining:
            time.sleep(remaining / 1_000_000_000)
    if new_open() != last:
        raise ValueError("prior operation changed")


def _calendar281(last, cfg, sample):
    expiry = _prior281(last, cfg)
    _remaining281(sample, cfg, expiry)
    if sample["begin"] < expiry:
        raise ValueError("prior control interval has not expired")


def adapt(source, leg, *, result="PAIR278-RESULT1"):
    """Install the open-service wait and an independent pre-spend check."""
    if leg not in ("A", "B") or result not in ("PAIR278-RESULT1", "PAIR278-ABORT1"):
        raise ValueError("unknown control link")
    control = mandate259._CONTROL
    s = session._once(source, control.format(control="PAIR278", result="RENDER276-RESULT1"),
                      control.format(control="PAIR283", result=result))
    s = session._once(s, "known('RENDER276-RESULT1',event)", f"known({result!r},event)")
    hooks = "\n".join(getsource(fn) for fn in
                      (_expiry281, _remaining281, _prior281, _open281, _calendar281))
    check = " hits=ctl['diagnosis'](calendar['rows'],(e+999)//1000)"
    addition = " _calendar281(last,b.cfg,calendar)\n" + check
    # Put the exact calendar guard in the existing edit list so the
    # offline builder also verifies the final pre-issuance program.
    head = "for _before238,_after238 in ("
    s = session._once(s, head, head + repr((check, addition)) + ", ")
    s = session._once(s, "exec(start_src)\n", hooks + "\nexec(start_src)\n")
    name = "b53" if leg == "B" else "a44"
    run = f"def run(name):\n assert name=={name!r}\n"
    s = session._once(s, run, run + " _open281(p/name)\n")
    compile(s, "<interval281>", "exec", dont_inherit=True)
    return s
