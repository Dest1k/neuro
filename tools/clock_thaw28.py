"""Read-only cgroup component from CLOCKTHAW28, without any site bindings."""

import contextlib
import os
import select
import time
from pathlib import Path


def ident28(st):
    return [st.st_dev, st.st_ino]


def parse28(raw):
    rows = [x.split() for x in raw.decode("ascii").splitlines()]
    assert len(rows) == 2 and all(len(r) == 2 for r in rows)
    v = dict(rows)
    assert (
        set(v) == {"populated", "frozen"}
        and v["populated"] == "1"
        and v["frozen"] in ("0", "1")
    )
    return int(v["frozen"])


def boundary28(cg28, directory, ev, fr, identity):
    assert ident28(os.fstat(directory)) == identity == ident28(cg28.lstat())
    a = os.pread(fr, 32, 0)
    status = parse28(os.pread(ev, 512, 0))
    assert a == os.pread(fr, 32, 0) == str(status).encode() + b"\n"
    assert ident28(cg28.lstat()) == identity
    return status


def wake28(fd, ms):
    assert type(ms) == int and 0 < ms <= 28000
    events = select.poll()
    events.register(fd, select.POLLPRI)
    signaled = events.poll(ms)
    assert len(signaled) == 1 and signaled[0][0] == fd
    assert signaled[0][1] in (select.POLLPRI, select.POLLPRI | select.POLLERR)


def observe_once(directory_path, watch, ms=0):
    """Return the directory identity after a verified thaw or immediate zero.

    Linux cgroup v2 only. The caller supplies the path and an empty dict.
    The timeout covers one notification only. No signal grants permission.
    """
    if not __debug__ or watch or type(ms) is not int or not 0 <= ms <= 28000:
        raise ValueError("invalid mode, record or event budget")
    sample = {}
    cg28 = Path(directory_path)
    flags = os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW
    with contextlib.ExitStack() as stack:

        def pin(path, flags, base=None):
            f = os.open(path, flags, dir_fd=base)
            stack.callback(os.close, f)
            return f

        directory = pin(cg28, flags | os.O_DIRECTORY)
        identity = ident28(os.fstat(directory))
        ev = pin("cgroup.events", flags, directory)
        fr = pin("cgroup.freeze", flags, directory)
        args = cg28, directory, ev, fr, identity
        first = boundary28(*args)
        sample.update(
            identity=identity, first=first, begin=time.monotonic_ns(), wait_ms=ms
        )
        if first == 1 and ms:
            wake28(ev, ms)
            sample["signal"] = time.monotonic_ns()
            assert 0 < sample["signal"] - sample["begin"] < ms * 10**6
        final = boundary28(*args)
        sample.update(final=final, end=time.monotonic_ns(), populated=1, freeze=final)
        assert final == 0 and (first == 0 or "signal" in sample)
    watch.update(sample)
    return identity
