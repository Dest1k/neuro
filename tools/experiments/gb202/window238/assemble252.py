# SPDX-License-Identifier: MIT
"""Join authenticated template bytes offline. No issuance, transport or service calls."""
from copy import deepcopy
from hashlib import sha256
from tools.experiments.gb202.window238 import (
    bindings, bundle, guard252, observe252, pair249, resume265, site252,
)

JOB, POST, ONE = "release/job.py", "release/post.py", "release/one.py"
POST_LINK = "assert __debug__ and src.resolve()==src and hashlib.sha256(src.read_bytes()).hexdigest()=="


def checks(job, one):
    # Same coverage as the two-control builder, including both body length
    # checks, the control record, and client launch.
    def part(a, b):
        if job.count(a) != 1 or job.count(b) != 1 or job.index(a) >= job.index(b):
            raise ValueError("ambiguous check sequence")
        return job[job.index(a):job.index(b)]
    text = (part("def body_exchange", "    from concurrent.futures import ThreadPoolExecutor")
            + part("def metrics26", "def idle(held):") + one)
    return sha256(text.encode()).hexdigest()


def sources(originals, leg, *, operator, timer, resume=False, readback278=False, package=None):
    """Prepare a copy with the new client and independent observer, before site binding.

    All inputs come from verified manifests. The caller owns session binding,
    deployment identity, freshness and worker placement.
    """
    if (readback278 and not resume) or ((package is not None) != (readback278 and leg == "B")):
        raise ValueError("paired reader requires resume on both legs and package only on B")
    t = pair249.schedule(leg)
    before = {k: originals[k].decode() for k in bindings.REQUIRED}
    built, _ = bundle.build(t, before, **operator)
    files = pair249.configure_request(built, originals["release/client.py"])
    files["release/board.py"] = originals["release/board.py"].decode()
    job = guard252.adapt(files[JOB], leg, **timer)
    if resume:
        job = resume265.job(job)
        if readback278:
            # Shared code must remain byte-identical across the two request
            # paths. The control never invokes the worker's resume callback.
            from tools.experiments.gb202.window238 import adapter278
            job = adapter278.job(job, files["release/readback.py"].encode(), leg)
        if leg == "B":
            worker = resume265.worker(originals["release/worker25.py"].decode())
            if package is not None:
                from tools.experiments.gb202.window238 import package278
                worker = adapter278.worker(package278.worker(worker, package), package["package/check278"])
            files["release/worker25.py"] = worker
            files["session81.py"] = resume265.with_worker_pin(files["session81.py"], worker)
    one = originals[ONE].decode()
    old = checks(before[JOB], one)
    updated = checks(job, one)
    if old == updated:
        raise ValueError("unmodified request checks")
    job = observe252._once(job, "CHECKS26="+repr(old), "CHECKS26="+repr(updated))
    files[POST] = bindings._link(files[POST], POST_LINK, files[JOB], job)
    files[JOB] = job
    files["release/steps.inc"] = observe252.steps(files["release/steps.inc"], leg)
    files["controller.py"] = observe252.controller(files["controller.py"], leg)
    for name in (JOB, POST):
        compile(files[name], name, "exec", dont_inherit=True)
    return files


def initial_b(origin, ids, generation):
    """Keep the reconciled G03 state and continuous-usage request as supplied."""
    if type(ids) is not list or len(ids) != 4 or len(set(ids)) != 4:
        raise ValueError("four distinct physical bindings required")
    return deepcopy(dict(origin, physical_uuids=ids, uuid=ids[0],
                         worker_generation=generation, generation252=generation))


def after_b(previous, generation, *, folder, verified, restored, recovered81):
    """Build A from the operator's verified return of B.

    The caller authenticates the closure, worker retirement and proof files.
    recovered81 is the pinned session's existing reconciliation function.
    Its fresh_cfg assigns into a nested services dictionary.
    """
    if (generation == previous["generation252"]
            or previous["generation252"] != previous["worker_generation"]
            or verified["http"] != [200, 200, 401]
            or not all(verified[k] is True for k in ("ok", "released", "protections", "missing"))):
        raise ValueError("expected a fresh control after a verified worker return")
    result = recovered81(folder, verified, verified["final"], restored, deepcopy(previous))
    result["physical_uuids"] = list(previous["physical_uuids"])
    result["generation252"] = generation
    return deepcopy(result)


def release(originals, files, cfg, *, origin, previous=None):
    """Fill fresh cfg and return exactly the per-leg inventory, with session files separate."""
    updated = site252.rebind(files, cfg, origin=origin, previous=previous)
    out = dict(originals)
    expected = {"controller.py"} | {"release/" + n for n in
        (*site252._literal(updated["controller.py"], "GUEST"), "common.inc", "stage.inc", "steps.inc")}
    session = {"session81.py", "local_retire81.py"}
    if set(out) != expected or set(updated)-expected != session:
        raise ValueError("unmatched release inventory")
    for k in updated.keys() - session:
        out[k] = updated[k].encode()
    if site252._literal(updated[JOB], "CHECKS26") != checks(updated[JOB], out[ONE].decode()):
        raise ValueError("unmatched paired checks")
    return out, {k: updated[k].encode() for k in session}
