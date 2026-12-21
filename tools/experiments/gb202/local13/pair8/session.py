"""Scope one closure and reconcile the independent post even on an interrupted launch."""
from contextlib import contextmanager
import time

NS = 10**9


def check(row):
    assert not row["closed"] and "unconfirmed" not in row and "return-unconfirmed" not in row
    if "no-cut" in row:
        assert not row.keys() & {"entry","cut","drained","opened","verified"}
        return False
    start = row["entry"]["start"]
    verification = row["verified"]
    assert all(verification[k] is True for k in ("ok","stock","smoke"))
    assert start <= row["opened"]["at"] <= verification["opened"] <= verification["at"] <= row["done"]["at"]
    assert verification["elapsed_ns"] == verification["at"]-start < 285*NS
    assert row["done"]["at"]-start < 300*NS
    return True


@contextmanager
def window(wire, src, cmd, request, folder, save, live, guard, clock):
    packet = wire["encode"](src)
    started = None
    status = {}
    def call(name, **extra):
        recovery = name in ("reopen","readback")
        key = "window-"+name+("-"+str(clock()) if name == "readback" else "")
        def before(_):
            if not recovery:
                live()
                save(folder/(key+"-intent.json"),dict(t=clock()))
                guard()
        return wire["exchange"](cmd,packet,dict(request,op=name,**extra),
                                (lambda:None) if recovery else guard,
                                lambda v:save(folder/(key+".json"),v),before)["result"]
    def open_once():
        if not (folder/"window-open-intent.json").exists():
            save(folder/"window-open-intent.json",dict(t=clock()))
            try:
                return call("reopen")
            except Exception:
                print("opening outcome unknown, independent verification only",flush=True)
    try:
        armed = call("arm")
        started = clock()
        quiet = call("cut",armed=armed)
        assert 0 < quiet["at"]-quiet["start"] < 13*NS
        print("window entered, delivery and drain checked",flush=True)
        guard()
        yield quiet,open_once,status
    finally:
        if started is not None:
            row = open_once()
            while clock()-started < 295*NS:
                if row is not None:
                    if {"unconfirmed","return-unconfirmed"} & row.keys():
                        raise RuntimeError("independent return incomplete")
                    if "done" in row or "no-cut" in row:
                        status.update(row)
                        restricted = check(row)
                        save(folder/"window-result.json",row)
                        print("access and resources verified" if restricted else "no cut",flush=True)
                        break
                time.sleep(.5)
                row = call("readback")
            else:
                raise RuntimeError("window readback missing")
