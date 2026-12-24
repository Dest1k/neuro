# SPDX-License-Identifier: MIT
"""Recover only the interval through A51 and B61, both proved stops before launch."""
from inspect import getsource

from tools.experiments.gb202.window238 import entry310, session


def _interval_source312(last, cfg):
    """Call after cfg_new(last). Never restore configuration from the interval source."""
    def need(condition):
        if not condition:
            raise ValueError("unverified A51 return or interval")

    need(last.name == "a51")
    need(sha(last / "closed.json") == "f3639036fcb249df3d7193e07a903e730aa23ea9487807732a14497202043ecc")
    closed = get(last / "closed.json")
    need(closed["proof"] == sha(last / "no-window.json"))
    need(closed["previous"] == sha(last / "issued.json"))
    need(closed["retirement"] == sha(last / "retire/slot.closed.json"))
    proof = get(last / "no-window.json")
    issued = get(last / "issued.json")
    need(issued["binding"] == sha(last / "binding.json"))
    bound = get(last / "binding.json")
    need(bound["pair_ref"] is None and bound["pair_proof"] is None)
    need(closed["no_window"] is proof["no_window"] is proof["return_ok"] is True)
    need(not proof["delivery_unknown"] and not proof["model_requests"] and not proof["delivery"])
    need(proof["independent_return"] == sha(last / "retire/verify.json"))
    gate = get(last / "retire/verify.json")["data"]["final"]
    need(gate == closed["final_gateway"] == proof["gateway"])
    need(gate["revision"] == cfg["floor"]["revision"] == issued["previous_revision"])
    need(cfg["last_seen"] == dict(gate, generation=cfg["APPGEN"], pid=cfg["PROXY"], interval=None))
    need(not (last / "preserved/baseline.json").exists())
    # A51 follows the worker return of B61. A51 itself had no worker.
    prior = last.parent / "b61"
    need(proof["previous_closed"] == prior.name)
    need(proof["previous_worker_closed_sha256"] == issued["previous"] == sha(prior / "worker-closed.json"))
    need(bound["config_origin"] == sha(prior / "retire/verify.json"))
    need(get(prior / "closed.json")["no_window"] is True)
    source = _interval_source310(prior, cfg)
    need(source.name == proof["previous_interval"] == "a50")
    need(proof["previous_baseline_sha256"] == sha(source / "preserved/baseline.json"))
    need(proof["previous_expiry"] == get(prior / "no-window.json")["previous_expiry"])
    return source


def adapt(source):
    """Edit a copy of the archived control template. Preserve live calendar validation."""
    session._pin(source, "a25f9415633f1dba6913b40d0e92f6a0f01036aca36a1ea13b45515420d5e79c")
    inner = entry310.selector()
    s = session._once(source, inner, inner + "\n\n" + getsource(_interval_source312))
    s = session._once(s, "last = _interval_source310(last, cfg)", "last = _interval_source312(last, cfg)")
    compile(s, "<interval312>", "exec", dont_inherit=True)
    return s
