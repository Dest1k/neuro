"""Read-only, fail-closed PAIR6 review and recall checks on Sol's operator.

Use the canonical project and the peer installation pinned by the operator.
An acceptance concerns the reviewed version only. The caller separately
reconciles owner instructions, effects, windows, physical admission and spend.
"""

import hashlib
import os
from pathlib import Path
import re
from types import SimpleNamespace


TASK = "NEURO-LOCAL13-20261221"
PAIR = "ASTRA-SOL-NEURO-LOCAL13-20261221-R1-PAIR6"
CHARTER = "d9bfa1d284bc9e5214cc75defbdf198417e78d993d95ee93b214f7dce3b9dd8c"


def _require(ok, reason):
    if not ok:
        raise RuntimeError(reason)


def _read(path):
    _require(path.resolve(strict=True) == path and path.is_file(), "noncanonical input")
    return path.read_bytes()


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _message(api, team, event, sender, recipient, reply):
    ref, message, path = api["stored_message"](team, event, recipient)
    route = (event, sender, recipient, "CONTROL", TASK, 1, 5, reply)
    fields = ("event_id", "sender", "recipient", "kind", "task_id", "attempt",
              "authority_epoch", "reply_to")
    _require(tuple(message[k] for k in fields) == route, "mismatched authority")
    payload = api["authenticate_raw_reference"](message["ref"], "payload")
    raw = _read(payload)
    _require(_sha(raw) == message["ref"]["sha256"], "changed payload")
    return ref["message"]["sha256"], message, path, raw.decode("utf-8")


def _last(team, event, path):
    inbox = team/"queues/sol/inbox"
    _require(path == inbox/(event+".json"), "inactive signal")
    stamp = path.stat().st_mtime_ns
    for folder in (inbox, inbox.parent/"processed"):
        for p in folder.iterdir():
            if p.suffix == ".json" and p != path:
                _require(p.stat().st_mtime_ns < stamp, "later or ambiguous signal")


def _verify(api, team, event, version, reply):
    _require(api["role_state"](team)["epoch"] == 5, "epoch changed")
    sent, _, _, proposal = _message(api, team, reply, "sol", "astra", PAIR)
    _require(re.search(r"\b" + version + r"\b", proposal), "different proposal")
    received, msg, path, body = _message(api, team, event, "astra", "sol", reply)
    accept = "ACCEPT LOCAL13 GPU0 T-C SHA256 " + version
    _require([s for s in body.splitlines() if s.lstrip().startswith("ACCEPT")] == [accept],
             "missing or ambiguous version acceptance")
    records = api["receipt_candidates"](team, event, "sol", msg)
    _require([r["state"] for r in records] == ["received", "started"], "receipt state")
    times = [api["parse_utc"](r["created_at"], "receipt") for r in records]
    _require(times[0] <= times[1], "reversed receipt times")
    _last(team, event, path)
    _require(not os.path.lexists(team/"stop-requests"/(TASK+"--1.json")), "stop")
    try:
        decision = api["command_check_stop"](SimpleNamespace(task_id=TASK, attempt=1), team)
    except SystemExit as exc:
        raise RuntimeError("stop") from exc
    _require(decision == dict(status="CONTINUE", task_id=TASK, attempt=1), "stop check")
    return sent, received, records


def make_guard(team: Path, tree: Path, event: str, version: str, reply: str):
    """Call at entry and again on every issue. A failed check is terminal."""
    _require(re.fullmatch("[0-9a-f]{64}", version), "version format")
    program = team/"bin/friday_kimi_peer.py"
    source = _read(program)
    api = {"__name__": "_pair6_peer", "__file__": str(program)}
    exec(compile(source, str(program), "exec"), api)
    _require(api["DEFAULT_ROOT"] == team, "wrong channel")
    identity = os.getpid(), os.getppid()
    baseline = None
    revoked = False

    def check():
        nonlocal baseline, revoked
        _require(not revoked, "revoked")
        revoked = True
        _require(identity == (os.getpid(), os.getppid()), "operator changed")
        _require(source == _read(program), "peer changed")
        _require(_sha(_read(tree/"AGENTS.md")) == CHARTER, "owner rules changed")
        state = _verify(api, team, event, version, reply)
        _require(baseline is None or baseline == state, "review changed")
        baseline = state
        revoked = False

    check()
    return check
