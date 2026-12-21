"""Adapt the last sealed LOCAL13 sources in memory before building a NEW operation.

No site calls, writes, authorizations or changes to sealed bundles. The caller
must bind the new reply, private directory, generation and manifest separately.
"""
import ast
import hashlib
import inspect

AUTHORITY = "f3294ad5e9089b51699acb1fa07fa5518dde06af838a34203ae2cea5c1aa6994"
CONTROL = "43ca3ed26cc35020c1c3753682dbb13cc6cb9087e6ab8a3c47d8853ac16501b2"
CHARTER = "61e217894b4d5094a4d87b9cf00fdb5e4484a04e1666827d79af02eada3d19d2"
OLD = "d9bfa1d284bc9e5214cc75defbdf198417e78d993d95ee93b214f7dce3b9dd8c"


def _independent(api, team, path):
    # A different task alone is insufficient. A CONTROL can also change the
    # whole program. Use the existing REVIEW route for independent criticism.
    def checked_body(msg):
        raw = _read(api["authenticate_raw_reference"](msg["ref"], "payload"))
        _require(_sha(raw) == msg["ref"]["sha256"], "changed independent payload")
        return raw

    _, m, actual = api["stored_message"](team, path.stem, "sol")
    if (actual != path or m["authority_epoch"] != 5 or m["task_id"] == TASK
            or m["sender"] not in ("astra", "kimi")
            or m["kind"] not in ("REVIEW", "CONTROL")):
        return False
    expected = f'{m["sender"].upper()}-SOL-{m["task_id"]}-R{m["attempt"]}'
    if m["reply_to"] is not None:
        # Only the original author can withdraw that exact independent brief.
        # A plain STOP, CANCEL or free-form CONTROL still stops issuance.
        if (m["kind"] != "CONTROL" or m["reply_to"] != expected
                or m["event_id"] != expected + "-STOP1"):
            return False
        ref, root, _ = api["stored_message"](team, expected, "sol")
        route = ("sender", "recipient", "task_id", "attempt", "authority_epoch")
        if (root["reply_to"] is not None or root["kind"] not in ("REVIEW", "CONTROL")
                or any(root[k] != m[k] for k in route)):
            return False
        sha = ref["message"]["sha256"]
        stop = f'INDEPENDENT STOP {m["task_id"]} R{m["attempt"]} {sha}'.encode()
        if checked_body(m) not in (stop, stop + b"\n"):
            return False
        m = root
    # Validate the root even when it predates the current operation.
    if m["event_id"] != expected:
        return False
    raw = checked_body(m)
    # A standalone reference to a review or engineering brief in NEURO.
    # No free text can hide a stop, replacement, or other operating decision.
    verb = "REVIEW" if m["kind"] == "REVIEW" else "WORK"
    prefix = f'INDEPENDENT {verb} {m["task_id"]} R{m["attempt"]} '
    return re.fullmatch(re.escape(prefix) + r"[0-9a-f]{40}:docs/(?:[A-Za-z0-9_-]+/)*"
                        r"[A-Za-z0-9_-]+\.md\n?", raw.decode("utf-8")) is not None


def _current(api, team, event, path):
    inbox = team/"queues/sol/inbox"
    _require(path == inbox/(event+".json"), "inactive signal")
    stamp = path.stat().st_mtime_ns
    for folder in (inbox, inbox.parent/"processed"):
        for p in folder.iterdir():
            if p.suffix != ".json" or p == path or p.lstat().st_mtime_ns < stamp:
                continue
            _require(_independent(api, team, p), "later or ambiguous authority")


def reserve(private, folder, auth, event, version, save, proposal):
    # The authenticated proposal lives in Sol's stable operation directory.
    # No checkout, relocated bundle or caller-selected root can move the spend.
    base = Path(proposal["ref"]["path"]).parent
    assert private.resolve(strict=True) == private and folder == private/"issue"
    assert private.parent == base and not os.path.lexists(folder)
    assert re.fullmatch("[a-f0-9]{64}", auth)
    assert re.fullmatch("ASTRA-SOL-NEURO-LOCAL13-20261221-R1-[A-Z0-9-]+", event)
    # Durable one-shot spend. The caller links it into the GPU0 slot before any
    # effects. Losing the process releases flock but leaves this intent visible.
    spent = base/("spent-"+event+".json")
    pending = base/"gpu0-inflight.json"
    assert not os.path.lexists(pending), "reconcile previous GPU0 effect"
    save(spent, dict(event=event, authority=auth, seal=version))
    folder.mkdir(mode=0o700)
    return spent, pending


def finish(slot, lock):
    spent, pending = slot
    assert not pending.is_symlink() and pending.samefile(spent)
    pending.unlink()
    os.fsync(lock)


def scoped_history(operator, namespace):
    # Reuse the pinned private verifier, including all predecessor evidence,
    # explicit emergency cancellation and collisions with the current issue.
    data = read(operator, OP).decode()
    node, = [n for n in ast.parse(data).body if getattr(n, "name", None) == "history_scope"]
    source = ast.get_source_segment(data, node)
    prior, = [line for line in source.splitlines() if line.startswith(" prior={")]
    start = source.index(" for k in roots:\n")
    end = source.index(" for k in prior:\n")
    # Required archive roots stay private. Older optional kits do not have
    # to be present. Retain the old explicit shared CANCEL convention.
    checks = """ assert not any(os.path.lexists(k/'CANCEL') for k in roots)
 for k in roots:
  if not os.path.lexists(k): continue
  assert k.resolve(strict=True)==k and k.is_dir()
  for x in os.listdir(k):
   if x.startswith('bc55-') and k/x not in prior:
    # Legacy controllers publish request.json before the first command.
    p=k/x
    assert p.resolve(strict=True)==p and p.is_dir()
    assert not any(os.path.lexists(p/name) for name in ('request.json','intent.json','attempt.json'))
 for k in {D,D.parent}|{p.parent for p in prior}:
  info=k.lstat()
  assert k.resolve()==k and stat.S_ISDIR(info.st_mode) and info.st_uid==os.getuid() and stat.S_IMODE(info.st_mode)==0o700
"""
    scope = dict(namespace)
    code = source[:start] + prior + "\n" + checks + source[end:]
    exec(compile(code, str(operator), "exec"), scope)
    return scope["history_scope"]


def prepare(units):
    """Replace the old checks once, before the next assembly seals its files."""
    if not __debug__:
        raise ValueError("assertions required")
    if set(units) != {"authority.py", "control.py"}:
        raise ValueError("expected only the two pinned source units")

    def source(name, digest):
        data = units[name]
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError("unrecognized base "+name)
        assert data.count(OLD.encode()) == 1
        return data.decode().replace(OLD, CHARTER)

    auth = source("authority.py", AUTHORITY)
    ctrl = source("control.py", CONTROL)
    begin, end = auth.index("def _last("), auth.index("def _verify(")
    auth = (auth[:begin] + inspect.getsource(_independent) + "\n\n"
            + inspect.getsource(_current) + "\n\n" + auth[end:])
    assert auth.count("_last(team, event, path)") == 1
    auth = auth.replace("_last(team, event, path)", "_current(api, team, event, path)")
    assert auth.count("        revoked = False") == 1
    auth = auth.replace("        revoked = False", "        revoked = False\n        return state[:2]")
    anchor = '    op["history_scope"](event,auth)'
    assert ctrl.count(anchor) == 3 and ctrl.count("    folder.mkdir(mode=0o700)") == 1
    ctrl = ctrl.replace(anchor, '    history(event,auth)')
    ctrl = ctrl.replace("    history(event,auth)",
                        '    history = scoped_history(root/"tcpack14/operator.py", op)\n'
                        '    history(event,auth)', 1)
    assert ctrl.count("    lock = os.open(private,") == 1
    ctrl = ctrl.replace("    lock = os.open(private,", "    lock = os.open(private.parent,")
    # The per-event spend survives preflight. Only mark an outstanding
    # hardware effect immediately before the first window command.
    window = '    with session["window"]('
    assert ctrl.count(window) == 1
    ctrl = ctrl.replace(window, '    os.link(*slot)\n    os.fsync(lock)\n' + window)
    ctrl = ctrl.replace("    folder.mkdir(mode=0o700)",
                        '    sent, received = gate()\n'
                        '    assert auth == received\n'
                        '    proposal = json.loads(read(team/"messages"/(REPLY+".json"), sent))\n'
                        '    slot = reserve(private, folder, auth, event, version, save, proposal)')
    done = '    save(folder/"result.json",op["report"](status,folder))'
    assert ctrl.count(done) == 1
    ctrl = ctrl.replace(done, done + "\n    finish(slot, lock)")
    i = ctrl.index("def run(")
    ctrl = (ctrl[:i] + inspect.getsource(reserve) + "\n\n"
            + inspect.getsource(finish) + "\n\n" + inspect.getsource(scoped_history) + "\n\n" + ctrl[i:])
    compile(auth, "authority.py", "exec")
    compile(ctrl, "control.py", "exec")
    return {**units, "authority.py": auth.encode(), "control.py": ctrl.encode()}
