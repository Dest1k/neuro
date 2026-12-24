# SPDX-License-Identifier: MIT
"""Recover the last actual interval after a proved pre-launch stop.

Use only after new_open and cfg_new check the current spent operation,
service recovery and worker return. The lookup affects expiry only.
The operation, configuration and ledger anchor remain the latest ones.
"""
from inspect import getsource

from tools.experiments.gb202.window238 import interval281, session


def _interval_source304(last, cfg):
    close = get(last / "closed.json")
    if "no_window" not in close or close["no_window"] is False:
        return last

    def need(ok):
        if not ok:
            raise ValueError("unverified no-window predecessor")

    # A49 is the only interval that can precede this particular B60.
    # A missing baseline alone must never trigger this branch.
    need(last.name == "b60" and close["no_window"] is True)
    source = last.parent / "a49"
    # This sealed no-window record identifies the exact baseline and its expiry.
    need(sha(last / "closed.json") == "aec30bf20756e9646e1b896e4b56e8e15cb6b3cba8419d2c09d6dd41eef498e2")
    need(close["proof"] == sha(last / "no-window.json"))
    proof = get(last / "no-window.json")
    issued = get(last / "issued.json")
    bind = get(last / "binding.json")
    worker = get(last / "worker-closed.json")
    need(close["previous"] == sha(last / "issued.json"))
    need(issued["binding"] == sha(last / "binding.json"))
    need(issued["previous"] == sha(source / "closed.json"))
    need(bind["pair_ref"] == proof["previous_interval"] == source.name)
    need(bind["pair_proof"] == sha(source / "success-evidence.json"))
    need(bind["config_origin"] == sha(source / "retire/verify.json"))
    need(worker["previous"] == sha(last / "closed.json") and worker["operation"] == close["operation"])
    need(worker["worker_restored"] is worker["service_verified"] is True and worker["remaining"] == 0)
    need(proof["gateway"]["revision"] == cfg["floor"]["revision"] == issued["previous_revision"])
    need(not (last / "preserved/baseline.json").exists())
    baseline = source / "preserved/baseline.json"
    need(sha(baseline) == proof["previous_baseline_sha256"])
    need(_expiry281(get(baseline)["row"], cfg) == proof["previous_expiry"])
    return source


def adapt(source):
    """Patch the common lookup used by both the open wait and calendar gate."""
    original = getsource(interval281._prior281)
    first, body = original.split("\n", 1)
    replacement = getsource(_interval_source304) + "\n\n" + first + "\n"
    replacement += "    last = _interval_source304(last, cfg)\n" + body
    updated = session._once(source, original, replacement)
    compile(updated, "<interval304>", "exec", dont_inherit=True)
    return updated
