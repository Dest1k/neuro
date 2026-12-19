"""OWNER43. Pure replay of the admission rules for an already verified clock reader."""

import hashlib
from functools import partial


def _fresh(ticket):
    _, m, row = ticket
    now = m.stamp()
    m.continuity(row, now)
    if (
        not now["boottime_ns"]
        < row["expires_boottime_ns"]
        == row["boottime_ns"] + 1_300_000_000
    ):
        raise ValueError("expired clock")


_first_clock = object()


def check(m, source, sha, release, expected=_first_clock, previous=None):
    fd = m.open_dir()
    try:
        # Calls validate() then assess() with current kernel state.
        row, rc = m.read_once(fd, source, sha)
    finally:
        release(fd)
    if not (
        type(rc) is int
        and rc == 0
        and row["gpu_ok"] is True
        and row["entry_ok"] is True
        and 0 <= row["bound_s"] < 0.250
        and row["source"] == source
        and row["config_sha256"] == sha
    ):
        raise ValueError("clock denied")
    ident = (
        *m.binding(row),
        row["monitor_pid"],
        row["monitor_start_ticks"],
        source,
        sha,
    )
    tag = hashlib.sha256(repr(ident).encode()).hexdigest()
    if expected is not _first_clock and tag != expected:
        raise ValueError("clock instance")
    if previous is not None:
        _fresh(previous)
        if previous[0] != tag or previous[2]["boottime_ns"] > row["boottime_ns"]:
            raise ValueError("clock changed")
    ticket = tag, m, row
    _fresh(ticket)
    return ticket


class Fake:
    now = 100
    rc = 0

    def __init__(self):
        self.data = {
            "boot_id": "boot",
            "invocation_id": "inv",
            "pid": 3,
            "start_ticks": 4,
            "restarts": 0,
            "monitor_pid": 5,
            "monitor_start_ticks": 6,
            "boottime_ns": 100,
            "expires_boottime_ns": 1_300_000_100,
            "source": "fixture",
            "config_sha256": "config",
            "bound_s": 0.249999999,
            "gpu_ok": True,
            "entry_ok": True,
        }

    def stamp(self):
        return {"boottime_ns": self.now}

    def continuity(self, row, now):
        if not 0 <= now["boottime_ns"] - row["boottime_ns"] < 1_300_000_000:
            raise ValueError("age")

    def open_dir(self):
        return 17

    def read_once(self, fd, source, sha):
        assert (fd, source, sha) == (17, "fixture", "config")
        return self.data.copy(), self.rc

    def binding(self, row):
        return tuple(
            row[k]
            for k in ("boot_id", "invocation_id", "pid", "start_ticks", "restarts")
        )


def replay():
    f = Fake()
    closed = []
    clock_ok = partial(check, f, "fixture", "config", closed.append)
    ticket = clock_ok()
    assert closed == [17]
    tag = ticket[0]
    failed = []

    def reject(name, fn):
        try:
            fn()
        except ValueError:
            failed.append(name)
            return
        raise AssertionError(name)

    for rc in (1, 2, -1, False, None):
        f.rc = rc
        reject("rc=" + str(rc), clock_ok)
    f.rc = 0
    reject("missing expected binding", lambda: clock_ok(None))
    for key, value in [
        ("entry_ok", False),
        ("gpu_ok", False),
        ("gpu_ok", 1),
        ("bound_s", 0.250),
        ("bound_s", 0.250001),
        ("bound_s", float("nan")),
        ("source", "wrong"),
        ("config_sha256", "other"),
        ("expires_boottime_ns", 1_300_000_101),
        ("boottime_ns", 101),
        ("boot_id", "new"),
        ("invocation_id", "new"),
        ("pid", 7),
        ("start_ticks", 8),
        ("restarts", 1),
        ("monitor_pid", 9),
        ("monitor_start_ticks", 10),
    ]:
        f.data = dict(Fake().data, **{key: value})
        reject(key, lambda: clock_ok(tag))
    f.data = Fake().data.copy()
    f.now = 1_300_000_099
    _fresh(ticket)
    f.now += 1
    reject("exact TTL", lambda: _fresh(ticket))
    reject("stale read", clock_ok)
    f.data.update(boottime_ns=f.now, expires_boottime_ns=f.now + 1_300_000_000)
    reject("late renewal", lambda: clock_ok(tag, ticket))
    assert clock_ok(tag)[0] == tag
    assert len(failed) == 26
    print("Synthetic rejection cases", len(failed), "positive near both limits OK")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Assertions are required")
    replay()
