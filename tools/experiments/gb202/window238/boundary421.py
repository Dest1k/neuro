# SPDX-License-Identifier: MIT
"""Exercise the actual permission slice with a synthetic clock and memory journal."""
import ast
from hashlib import sha256
from pathlib import Path
import sys
from types import SimpleNamespace


def parse(name, digest):
    data = (Path(sys.argv[1]) / name).read_bytes()
    if sha256(data).hexdigest() != digest:
        raise ValueError(name)
    return ast.parse(data)


def permission_nodes():
    probe = parse("probe415.py", "f69f02a6d806bc388ad5f7ee078aad75d356fb18027a78967ef171b99718d1c6")
    slot = parse("slot415.py", "65f0ee30bf41805d1360e7b5ebcde5c60fcf295a7016ffd7949878301be3fa4a")
    return probe, slot


def node(source, name):
    (one,) = [x for x in ast.walk(source) if getattr(x, "name", "") == name]
    return one


def compile_slice():
    # Keep the original callback and the parent operations from the permission
    # check to the single B send. There are no sockets or processes here.
    probe, slot = permission_nodes()
    auth = node(probe, "authorize")
    block = [x for x in ast.walk(node(probe, "exchange"))
             if isinstance(x, ast.Expr) and 112 <= x.lineno <= 114]
    assert [x.lineno for x in block] == [112, 113, 114]
    wrapper = ast.parse("""
def step(self, target, cid, inv, until, entry, body):
    allowed = False
    stamp = 1
    marker = 5
    identity = generation = 1
    rid = entry["rid"]
    verify = lambda: True
""").body[0]
    wrapper.body.append(auth)
    # The original exchange calls its interim timestamp 'stamp'. Keep it
    # distinct from the original marker start closed over by authorize().
    exchange = ast.parse("def emit(stamp): pass").body[0]
    exchange.body = block
    wrapper.body.extend([exchange, ast.parse("emit(2)").body[0]])
    nodes = [node(probe, name) for name in ("require", "remaining", "send")]
    nodes.extend([node(slot, "Spent"), wrapper])
    return compile(ast.fix_missing_locations(ast.Module(nodes, [])), "<permission>", "exec")


class Sent(Exception):
    """The local signal reached the mock transport."""


def run(fragment, mode):
    journal, events = {}, []
    t = 3
    revoked = mode == "before"

    def once(event, value):
        nonlocal t, revoked
        assert event not in journal
        journal[event] = value
        if event == "body-obs":
            events.append("record")
            if mode == "during_record":
                revoked = True
                events.append("revoke")
            if mode == "expiry":
                t = 5

    def send(data):
        assert data == b"B"
        if mode == "ipc_failure":
            raise BrokenPipeError()
        events.append("B")

        # Stop exactly at the local send, before any client response.
        raise Sent()

    def settimeout(value):
        nonlocal revoked
        if mode == "after_callback":
            revoked = True
            events.append("revoke")

    def clock():
        nonlocal t
        if mode == "post_callback_expiry" and "body-obs" in journal:
            if t == 5:
                return t
            t = 5
            return 4
        return t
    fake = SimpleNamespace(activation=lambda *_: 1, held=lambda: 1,
                           clock=clock, protect=lambda: not revoked)
    parent = SimpleNamespace(settimeout=settimeout, send=send)
    env = dict(clock=clock, parent=parent, NS=10**9)
    exec(fragment, env)
    spent = env["Spent"](SimpleNamespace(once=once), lambda *args: env["step"](fake, *args))
    try:
        spent("OBS", "c", "i", 8, {"rid": "synthetic"}, lambda *_: not revoked)
    except (ValueError, Sent, BrokenPipeError, TimeoutError) as err:
        return events, type(err).__name__
    raise AssertionError("unexpected fallthrough")


expected = {
    "before": ([], "ValueError"),
    "normal": (["record", "B"], "Sent"),
    "during_record": (["record", "revoke", "B"], "Sent"),
    "after_callback": (["record", "revoke", "B"], "Sent"),
    "expiry": (["record"], "ValueError"),
    "post_callback_expiry": (["record"], "TimeoutError"),
    "ipc_failure": (["record"], "BrokenPipeError"),
}


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) != 2:
        raise SystemExit("use python3 -IBS boundary421.py PRIVATE_OPERATOR_FIXTURE_DIR")
    fragment = compile_slice()
    for case, wanted in expected.items():
        observed = run(fragment, case)
        print(case, observed)
        assert observed == wanted
