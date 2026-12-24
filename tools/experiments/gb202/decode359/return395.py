# SPDX-License-Identifier: MIT
"""Offline source adapter for ADOPT389. No I/O or deployment on import.

Handle the fully activated trial only. The operator supplies trial_pin from
the operation's verified build, fresh trial_release observations, and a
restore_roles implementation that verifies both stopped instances as it
moves them. A missing adapter, job or effect must never grant a restart.
"""
from hashlib import sha256

BASE = "97d28065fdbe37dd7f9f6c0abe23aa1c8923a1059e3c8cb67e20ab734e7ecd87"

_TRIAL = '''
def release_active_trial(s, io, v, r, g, active):
    """Seal the trial generation before stopping the exact current owner."""
    require(all(callable(getattr(io, k, None)) for k in (
                "trial_pin", "trial_release", "restore_roles", "before_return", "ready",
                "manager_matches", "call")), "missing recovery adapter")
    trial = io.trial_pin(v, r)
    old = closed(g).stopped(v["boot"])
    require(trial.cid != g.pin.cid and active.pin == trial and active.boot == v["boot"]
            and active.mode == "spent" and active.owner != g.owner and int(active.owner, 16) != 0
            and active.seq == old.seq + 3, "not the activated trial")
    scope = a.instance(active)
    unit = a.unit(scope)
    pending = Gate(trial, "pending", boot=active.boot, until=active.until, seq=old.seq+1)
    require(active == replace(pending, mode="spent", owner=active.owner, seq=pending.seq+2),
            "unexpected trial state")
    with a.barrier(s, handover=True), s.lock():
        exclusive(s)
        require(s.read() == active and current(s)[0] == v and
                e.read(s, "fence")["stage"] == "active", "trial changed")
        # Dispatch digests include the generation. Verify C before rotating.
        saved = e.read(s, "legacy-release")
        job = legacy_job(s, v, g)
        require(saved["ended"] == asdict(old) and saved["job"] == digest(job)
                and type(saved["inactive"]) is int and saved["inactive"] > 0,
                "original release mismatch")
        key = digest(dict(snapshot=asdict(pending), target=scope, domain=e.domain(s)))
        require(e.read(s, "index-"+scope) == key and digest(e.read(s, "ticket-"+key)) == key
                and e.read(s, "claim-"+key) == e.read(s, "effect-"+key) == active.owner
                and a.owner_scope(s, active.owner) == scope, "unbound trial")
        e.rotate(s, "recover", active)
        req = e.freeze(s, "stop-model", active, scope)
        require(req.unit == unit, "wrong trial unit")

    def send():
        with a.barrier(s), s.lock():
            exclusive(s)
            require(s.read() == active and current(s)[0] == v, "trial changed before stop")
            e.once(s, "trial-stop-dispatched", digest(req.body.decode()))
        return req.post(io.call)

    reply, proof = stop_job.observed_stop(send, active.owner, unit=unit)
    require(reply.get("stopped") is True and reply.get("model_hold") is True
            and proof["stop_job_inv"] == active.owner, "unknown trial stop")
    e.once(s, "trial-stop-job", proof)
    ended = active.stopped(v["boot"])
    facts = io.trial_release(active, unit)
    stop_job.verify_stopped(proof, unit_name=unit, **facts["manager"])
    require(facts["boot"] == v["boot"] and facts["unit_name"] == unit
            and facts["pin"] == asdict(trial) and facts["restarts"] == 0
            and type(facts["inactive_at"]) is int and facts["inactive_at"] > 0
            and all(facts.get(k) is True for k in (
                "manager_clear","group_empty","container_exited","processes_gone",
                "gpu_released","engine_held","isolated","exclusive","no_pending_restart","power_ok")),
            "trial release unverified")
    with a.barrier(s, handover=True), s.lock():
        exclusive(s)
        command = json.loads(req.body)["command"]
        require((s.path/("spent-"+command)).read_text() == "stop-model"
                and current(s)[0] == v and s.read() == ended
                and 0 <= e.clock() - facts["at_ns"] <= v["age_ns"], "trial ended mismatch")
        e.once(s, "trial-release", dict(ended=asdict(ended), job=digest(proof), key=key))
    # The adapter verifies both exact pins and moves only stopped roles.
    # It runs under gate.lock and must not reacquire that lock or call the manager.
    with s.lock():
        exclusive(s)
        require(current(s)[0] == v and s.read() == ended, "trial changed before move")
        require(io.restore_roles(g.pin, trial) is True, "roles not restored")
        exclusive(s)
        require(s.read() == ended, "role move changed the slot")
    return ended


'''


def integrate(source):
    """Adapt only the immutable unissued source. Keep the original C startup."""
    if sha256(source.encode()).hexdigest() != BASE:
        raise ValueError("unexpected ADOPT389 source")
    start = source.index('    proof = e.read(s, "legacy-job")')
    end = source.index("    facts = io.release(r)", start)
    # Share the existing consumed-command check between both return paths.
    check = "def legacy_job(s, v, g):\n" + source[start:end] + "    return proof\n\n\n"
    source = source[:start] + "    proof = legacy_job(s, v, g)\n" + source[end:]
    start = source.index("def recover(s, io):")
    source = source[:start] + check + _TRIAL + source[start:]
    source = source.replace("    prior = released(s, io)", """    observed = s.read()
    from_trial = observed.mode == "spent" and observed.pin != g.pin
    prior = (release_active_trial(s, io, v, r, g, observed) if from_trial
             else released(s, io))""")
    source = source.replace('        e.rotate(s, "recover", prior)', '''        if from_trial:
            require(e.read(s, "fence") == e.read(s, "epoch-recover")
                    and e.read(s, "fence")["seq"] == observed.seq
                    and prior == observed.stopped(v["boot"])
                    and e.read(s, "trial-release")["ended"] == asdict(prior), "trial changed")
        else:
            e.rotate(s, "recover", prior)''')
    source = source.replace('require(s.read().pin == g.pin and s.read().ended == prior.receipt(v["boot"],g.owner),',
                            'require(from_trial or prior == closed(g).stopped(v["boot"]),')
    source = source.replace("and inv != g.owner\n", "and inv not in (g.owner, observed.owner)\n")
    compile(source, "<unissued trial recovery>", "exec")
    return source
