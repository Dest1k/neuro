# SPDX-License-Identifier: MIT
"""Offline interval selection after the specific pre-cut thermal stop in A54."""
from inspect import getsource

from tools.experiments.gb202.window238 import session


def _interval_source348(last, cfg):
    """Use the verified A54 configuration, with only the expiry inherited from B64."""
    def need(ok):
        if not ok:
            raise ValueError("unverified pre-cut return or previous interval")

    need(__debug__ and last.name == "a54")
    need(sha(last / "closed.json") == "7487efea7f719077b39e1f78c0ca6becc7492ae6951da9ec5871c1dc1199642a")
    close = get(last / "closed.json")
    proof = _pair_read(last)
    need(close["proof"] == sha(last / "prelaunch-evidence.json"))
    need(close["previous"] == sha(last / "issued.json"))
    issued = get(last / "issued.json")
    need(issued["operation"] == proof["operation"] and issued["generation"] == proof["generation"])
    need(proof["leg"] == "A" and proof["pair_ref"] is proof["pair_proof"] is None)
    need(proof["no_window"] is proof["no_hold"] is proof["aborted_no_request"] is True)
    need(proof["success"] is proof["hardware_trial"] is proof["worker_created"] is False)
    need(proof["return_verifier_ok"] is proof["return_ok"] is True)
    need(proof["delivery_unknown"] is proof["comparison_eligible"] is False)
    need(proof["model_requests"] == proof["delivery"] == proof["confirmed_exits"] == 0)
    need(not (last / "preserved/baseline.json").exists())
    restored = get(last / "preserved/restored.json")
    need(restored["gate"] == proof["gateway"] and proof["gateway"]["interval"] is None)

    slot = get(last / "retire/slot.closed.json")
    need(slot["intent"] == sha(last / "retire/slot.intent.json"))
    need(slot["slot_released"] and slot["service_available"] and slot["remaining"] == 0)
    need(slot["copies"] == proof["inventory"] and slot["spent_preserved"] == proof["spend"])
    need(get(last / "retire/slot.intent.json")["return_check"] == sha(last / "retire/verify.json"))
    verified = get(last / "retire/verify.json")["data"]
    need(all(verified[k] is True for k in ("ok", "missing", "released", "independent", "protections")))
    final = verified["final"]
    need(final == close["final_gateway"] and final["open"] and verified["http"] == [200, 200, 401])
    # The gateway had demand at restoration and again at final verification.
    # Only the intervening verified quiet sample anchors this configuration.
    quiet = verified["before"]
    need(quiet["open"] and not quiet["active"] and not quiet["pending"])
    need(cfg["floor"] == dict(quiet, interval=None))
    need(cfg["last_seen"] == dict(final, generation=cfg["APPGEN"], pid=cfg["PROXY"], interval=None))
    need(final["revision"] == quiet["revision"] == proof["gateway"]["revision"] == issued["previous_revision"])

    prior = last.parent / "b64"
    need(proof["previous_interval"] == "B64")
    need(issued["previous"] == proof["previous_worker_closed_sha256"] == sha(prior / "worker-closed.json"))
    worker = get(prior / "worker-closed.json")
    need(worker["previous"] == proof["previous_closed"] == sha(prior / "closed.json"))
    need(worker["worker_restored"] and worker["service_verified"] and worker["remaining"] == 0)
    need(worker["proof"] == sha(prior / "worker-retire/returned.json"))
    need(get(last / "binding.json")["config_origin"] == sha(prior / "retire/verify.json"))
    cert = _pair_read(prior)
    need(cert["operation"] == worker["operation"] and cert["leg"] == "B" and cert["success"])
    need(cert["comparison_eligible"] and cert["delivery"] == 2 and not cert["delivery_unknown"])
    baseline = prior / "preserved/baseline.json"
    need(proof["previous_baseline_sha256"] == sha(baseline))
    need(proof["previous_expiry"] == _expiry281(get(baseline)["row"], cfg))
    return prior, cert


def adapt(source):
    """Exercise all three calendar consumers in a copy. No new assignment or issuance."""
    session._pin(source, "243e44f75f6def467c26ef0558cfd8b9961b173ccb28aa69772534a02ce6db3f")
    marker = "def _prior281(last, cfg):\n"
    body = getsource(_interval_source348) + "\n" + marker + "    last, certificate = _interval_source348(last, cfg)\n"
    result = session._once(source, marker + "    certificate = _pair_read(last)\n", body)
    compile(result, "<interval348>", "exec", dont_inherit=True)
    return result
