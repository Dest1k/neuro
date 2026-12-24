# SPDX-License-Identifier: MIT
"""Observe the local grant between withdrawal and trigger publication."""

import ast
from contextlib import contextmanager
import fcntl
import hashlib
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
from unittest.mock import Mock


def load(path):
    source = path.read_bytes()
    if hashlib.sha256(source).hexdigest() != "b06e87e7866d16e2e5b8f668c1c39f01737616b0da27c192ac38b2f599ade463":
        raise ValueError("unexpected ABORT420 grant source")
    tree = ast.parse(source)
    tree.body = [n for n in tree.body if getattr(n, "name", "") in {"Grant", "withdraw"}]
    env = dict(os=os, fcntl=fcntl, require=require)
    exec(compile(tree, "<sealed grant>", "exec"), env)
    return env["Grant"], env["withdraw"]


def require(value, reason):
    if not value:
        raise ValueError(reason)


class Journal:
    def __init__(self, path):
        self.dir = path
        self.rows = {"slot-obs": dict(rid="test", inv="obs", at=1),
                     "body-obs": dict(rid="test", inv="obs", at=3)}

    def read(self, name):
        return self.rows[name]

    def has(self, name):
        return name in self.rows

    @contextmanager
    def lock(self):
        fd = os.open(self.dir, os.O_DIRECTORY | os.O_RDONLY)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            yield
        finally:
            os.close(fd)


def observe(grant_type, withdraw, publish_first):
    with tempfile.TemporaryDirectory() as path:
        log = Journal(Path(path))
        op = dict(plans={"OBS": {"rid": "test"}}, cutoff=5_000_000_000)
        sample = Mock(return_value=({"active": 1}, 6, 7))
        pair = SimpleNamespace(log=log, op=op, protect=lambda: True,
                               service=SimpleNamespace(_read=sample))
        authorize = Mock(return_value=True)
        authorize.verify.return_value = True
        grant = grant_type(pair, authorize, 3_000_000_001, lambda: 5)
        parent = Mock()
        grant(2)
        withdraw(log)
        if publish_first:
            log.rows["trigger"] = {"at": 4}
        try:
            grant.issue(parent)
        except ValueError as exc:
            require(str(exc) == "grant withdrawn or expired", "unexpected cause")
            if not publish_first:
                log.rows["trigger"] = {"at": 6}
            grant.reaped(900, 2)
            result = (parent.send.call_count, grant.attempted, sample.call_count,
                      grant.failure is exc, grant.child is not None)
        else:
            raise AssertionError("grant not withdrawn")
        return result


if __name__ == "__main__":
    cls, revoke = load(Path(sys.argv[1]))
    for published in (True, False):
        seen = observe(cls, revoke, published)
        print("trigger already published", published, "sends/attempt/sample/failure/exit", seen)
        require(seen == (0, False, int(published), published, published), "unexpected evidence")
