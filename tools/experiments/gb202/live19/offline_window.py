# SPDX-License-Identifier: MIT
"""Specialize the closed maintenance interval for a single local dispatch test.

Only the offline build imports this module. The operator owns the window,
the fresh operation, the package paths, independent return and telemetry.
"""
from hashlib import sha256
from inspect import getsource


def once(source, match, replacement):
    if source.count(match) != 1:
        raise ValueError(f"unexpected source near {match[:36]!r}")
    return source.replace(match, replacement)


def splice(source, start, end, text):
    left = source.index(start)
    right = source.index(end, left)
    return source[:left] + text + source[right:]


def verify_quiet(before, after):
    """No model work, including failed or partially delivered requests."""
    from decimal import Decimal
    if not before or before.keys() != after.keys():
        raise ValueError("engine metric coverage changed")
    for key in ("generation_tokens_total", "prompt_tokens_total",
                "e2e_request_latency_seconds_count", "request_generation_tokens_count"):
        old, new = Decimal(before[key]), Decimal(after[key])
        if not old.is_finite() or old < 0 or new != old:
            raise ValueError("engine request activity")


def offline_probe(ch, monitor, protect, current, perimeter, engine_before):
    global PROBE_UNRESOLVED
    from offline_burst import run
    from offline_burst import verify_kit
    root = P(PROBE_ROOT)
    kit, scratch = root / "worker25", root / "w25data"
    assert not os.path.lexists(slot) and not have("spent")
    verify_kit(kit, PROBE_UID, prefix=PROBE_PREFIX)
    assert perimeter() and monitor.check() and ch.step() == "idle"
    assert safe_status(ac.status(), True, True)
    budget = min(7_500_000_000, left58(EARLY58["commit"]) - 4*NS)
    assert budget == 7_500_000_000 and left58(EARLY58["spend"]) > 0
    assert protect() and ch.step() == "idle" and not os.path.lexists(slot)
    rec("spent", clients=[], origin=ORIGIN_PIN, widths=PROBE_WIDTHS, prefix=PROBE_PREFIX)
    PROBE_UNRESOLVED = True
    try:
        r = run(kit, scratch, PROBE_WIDTHS, expected["physical_uuids"][0], PROBE_UID,
                monitor, protect, time.monotonic_ns() + budget, current=current, prefix=PROBE_PREFIX)
    except BaseException as exc:
        rec("probe-failure", evidence=getattr(exc, "evidence", {}), reason=err(exc))
        raise
    rec("probe", result=r)
    assert r["released"] and r["group_empty"] and monitor.worker_gone()
    PROBE_UNRESOLVED = False
    assert r["status"] in ("ok", "inconclusive") and r["rc"] == (0 if r["status"] == "ok" else 3)
    assert not os.path.lexists(slot) and perimeter() and ch.step() == "idle"
    assert safe_status(ac.status(), True, True)
    cache, engine = extract26(metrics26())
    assert safe_status(ac.status(), True, True)
    verify_quiet(engine_before, engine)
    assert protect() and not have("verify-failed")
    assert ch.step("settled", True) == "settled"
    rec("settled", row=ch.last, cache=cache, engine=engine)


def check_result(rows, widths, prefix=None):
    """Validate a measured arm pair or an explicitly inconclusive observer race."""
    result = rows["probe"]["result"]
    assert rows["spent"]["clients"] == []
    assert rows["spent"]["widths"] == result["widths"] == list(widths)
    assert rows["spent"].get("prefix") == result.get("prefix") == prefix
    if prefix is not None:
        assert tuple(widths) == (2, 16) and type(prefix) is int and prefix in (1, 15)
        assert type(result["prefix"]) is int and type(rows["spent"]["prefix"]) is int
    else:
        assert 1 in widths
    assert result["launched"] and result["group_empty"] and result["released"]
    assert result["pid"] != result["ppid"] and result["observed"] >= 2
    state = result["hardware"]
    assert state["released"] and state["absent"] and state["pid"] == result["pid"]
    assert 0 < result["start_ns"] < result["end_ns"] < result["start_ns"] + 7_500_000_000
    assert set(result["journals"]) == {"template", "first", "second"}
    verify_quiet(rows["baseline"]["engine"], rows["settled"]["engine"])
    if result["rc"] == 3:
        assert result["status"] == "inconclusive" and result["report"] is None and not result["raw"]
        return False
    assert result["rc"] == 0 and result["status"] == "ok"
    assert result["report"]["backend"] == "sm120"
    for label, width in zip(("first", "second"), widths):
        arm = result["report"][label]
        assert arm["width"] == width and arm["held"]["count"] >= 2
        if prefix is None:
            assert 0 < arm["scan_wall_ns"] <= arm["timed_ns"]
        else:
            done = 1 if label == "first" else prefix
            assert type(arm["prefix"]) is int and arm["prefix"] == done
            assert arm["cancelled"] == width - done
            assert 0 <= arm["signal_to_drained_ns"] <= arm["signal_to_ack_ns"]
            assert 0 < arm["first_ready_ns"] <= arm["first_accounted_ns"]
    return True


def adapt_job(src, root, uid, widths, *, prefix=None):
    orders = ((1, 2), (2, 1), (1, 4), (4, 1), (1, 8), (8, 1), (1, 16), (16, 1))
    if prefix is not None:
        if type(prefix) is not int or prefix not in (1, 15):
            raise ValueError("unbound interruption point")
        orders = ((2, 16),)
    if tuple(widths) not in orders or any(type(w) is not int for w in widths):
        raise ValueError("unbound width order")
    if type(uid) is not int or uid <= 0 or not root.startswith("/"):
        raise ValueError("operator binding")
    constants = f"PROBE_WIDTHS={tuple(widths)!r}\nPROBE_ROOT={root!r}\nPROBE_UID={uid}\n"
    constants += f"PROBE_PREFIX={prefix!r}\nPROBE_UNRESOLVED=False\n"
    src = once(src, "        eligible55()\n        assert not have('released')",
               "        eligible55()\n"
               "        assert not any(os.path.lexists(P(PROBE_ROOT)/k) for k in ('STOP','CANCEL','REVOKE'))\n"
               "        assert not have('released')")
    # An unconfirmed subprocess exit leaves reopening to ExecStopPost after
    # cgroup teardown. The separate rescue unit keeps its original deadline.
    for marker in ("intent", "budget"):
        guard = f"if have('{marker}') and not have('released'):reopen()"
        src = once(src, guard, guard.replace("if have", "if not PROBE_UNRESOLVED and have"))
    src = splice(src, "def body_exchange(", "def trial():",
                 constants + getsource(verify_quiet) + "\n" + getsource(offline_probe) + "\n")
    src = splice(src, "    build=prepare()", "    monitor=Monitor(", "")
    src = splice(src, "                    if phase=='delivered'", "                protect()", "")
    src = splice(src, "    def span26(", "    worker=None", "")
    src = once(src, "cohort_plan=frozen", "cohort_plan=None")
    src = once(src, "        delivery_ready=threading.Condition(ch.lock)\n", "")
    src = splice(src, "        row=body_exchange(", "        with ch.lock:",
                 "        offline_probe(ch,monitor,protect,current25,protected,engine_before)\n")
    src = once(src, "            remove55('slot',slot)", "            assert not os.path.lexists(slot)")
    src = once(src, "    prepare()\n    check_open(history)",
               "    from offline_burst import verify_kit\n"
               "    verify_kit(P(PROBE_ROOT)/'worker25',PROBE_UID,prefix=PROBE_PREFIX)\n    check_open(history)")
    src = splice(src, "def prepare():", "wake94={}", "")
    forbidden = ("body_exchange(", "CohortPlan", "ch._control", "slot-installed", "import client")
    if any(token in src for token in forbidden):
        raise ValueError("unexpected client path")
    compile(src, "job.py", "exec")
    return src


def adapt_controller(src, guest, widths, *, prefix=None):
    src = splice(src, "GUEST=", "STAGED=", f"GUEST={tuple(guest)!r}\n")
    src = splice(src, '                                   ("before-body-1",', '        row = rows["success"]["sealed"]',
                 '                                   ("settled", 0, 0), ("sealed", 0, 0)):\n')
    src = splice(src, '        if name.startswith("before-body-"):', '        assert row["pending"] == 0 and row["active"] == sent', "")
    src = once(src, "control_delivered=2,", "control_delivered=0,")
    src = splice(src, "held spent slot-installed", " settled released success", "held spent baseline probe")
    src = once(src, "a,b,c=[rows[p]['row'] for p in ('baseline','before-body-1','settled')]",
               "a,c=[rows[p]['row'] for p in ('baseline','settled')]")
    src = once(src, " < b['at'] < c['at']", " < rows['probe']['t'][1] < c['at']")
    src = splice(src, "    wanted=rows['spent']['clients']", "    assert rows['hold']['miner']<",
                 "    assert not any(k.startswith(('client-', 'before-body-', 'slot-')) for k in rows)\n"
                 "    check_result(rows, PROBE_WIDTHS, PROBE_PREFIX)\n")
    src += f"\nPROBE_WIDTHS={tuple(widths)!r}\nPROBE_PREFIX={prefix!r}\n"
    src += getsource(verify_quiet) + "\n" + getsource(check_result)
    compile(src, "controller.py", "exec")
    return src


def adapt_files(files, root, uid, widths, modules, phase, board, *, prefix=None):
    """Only specialize a copy of the no-worker leg. Keep all recovery modules."""
    data = files.copy()
    for name in ("client", "one", "pair_wire", "serial_client", "control_witness"):
        del data[f"release/{name}.py"]
    old = data["release/job.py"]
    job = adapt_job(old.decode(), root, uid, widths, prefix=prefix).encode()
    data["release/job.py"] = job
    data["release/post.py"] = once(data["release/post.py"], sha256(old).hexdigest().encode(),
                                   sha256(job).hexdigest().encode())
    data["release/phases.py"] = phase(data["release/phases.py"].decode()).encode()
    data["release/board.py"] = board(data["release/board.py"].decode()).encode()
    for key in ("bct_identity.py", "observer.py", "offline_burst.py"):
        data["release/" + key] = modules[key]
    guest = sorted(k[8:] for k in data if k.startswith("release/") and k.endswith(".py"))
    data["controller.py"] = adapt_controller(data["controller.py"].decode(), guest, widths, prefix=prefix).encode()
    return data
