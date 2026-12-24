# SPDX-License-Identifier: MIT
"""Join authenticated template bytes offline. No issuance, transport or service calls."""
from hashlib import sha256
from tools.experiments.gb202.window238 import (
    bindings, bundle, guard252, observe252, pair249, site252,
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


def sources(originals, leg, *, operator, timer):
    """Prepare a copy with the new client and independent observer, before site binding.

    All inputs come from verified manifests. The caller owns session binding,
    deployment identity, freshness and worker placement.
    """
    t = pair249.schedule(leg)
    before = {k: originals[k].decode() for k in bindings.REQUIRED}
    built, _ = bundle.build(t, before, **operator)
    files = pair249.configure_request(built, originals["release/client.py"])
    job = guard252.adapt(files[JOB], leg, **timer)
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
