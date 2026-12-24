# SPDX-License-Identifier: MIT
"""Plan the two controls and prepare client-related sources in memory only."""
from hashlib import sha256

from tools.experiments.gb202.usage237 import client251
from tools.experiments.gb202.window238 import bindings, timing


def schedule(leg):
    if leg not in ("A", "B"):
        raise ValueError("unknown control")
    # B runs 450 ms + 70,450 ms of warmup activity in the unchanged worker.
    # This is headroom, never a request to wait out the entire stage.
    return timing.Timing(prepare_s=150, drain_s=55, switch_s=14,
                         load_s=0, compile_s=0, warmup_s=72 if leg == "B" else 0,
                         trial_s=8, rollback_s=30, stock_s=73, verify_s=27)


def update_request(job):
    """Use the verified per-operation template size at both clients and the gateway."""
    # Keep equality checks and the digest of each actual bound body.
    for old in ("assert len(data)==2948 and hashlib.sha256(data).hexdigest()==entry['body_sha256']",
                "args[0],entry['rid'],2948,stamp,entry['body_sha256']",
                "assert len(data)==2948 and 0<int(rid,16)"):
        job = client251._once(job, old, old.replace("2948", "expected['template'][0]"))
    return job


def configure_request(bundle, original):
    """Run after window238.bundle.build, before fresh site and timer binding.

    This returns source texts. Old identities and wire digests still block issuance.
    """
    out = dict(bundle)
    job = "release/job.py"
    post = "release/post.py"
    src = out[job]
    out[job] = update_request(src)
    out[post] = bindings._link(out[post], "assert __debug__ and src.resolve()==src "
                              "and hashlib.sha256(src.read_bytes()).hexdigest()==",
                              src, out[job])
    out["release/client.py"] = client251.adapt(original).decode()
    for name in (job, post, "release/client.py"):
        compile(out[name], name, "exec", dont_inherit=True)
    return out


def request_pins(prepared, old, template):
    """Tie both length/hash pairs to the one approved stream option change.

    The caller supplies the two bodies from the same authorized serializer.
    Only the size and SHA-256 of each new body leave this function.
    """
    def spec(body):
        return [len(body), sha256(body).hexdigest()]

    def blank_id(body):
        return body[:-1] + b',"request_id":"' + b"0" * 32 + b'"}'

    if (type(prepared) is not bytes or type(old) is not bytes or not old.endswith(b"}")
            or old.count(b'"include_usage":true') != 1
            or b'"continuous_usage_stats"' in old
            or spec(old) != template["wire"] or spec(blank_id(old)) != template["template"]
            or prepared != old.replace(b'"include_usage":true',
                                       b'"include_usage":true,"continuous_usage_stats":true')
            or len(blank_id(prepared)) > 65536):
        raise ValueError("unmatched controls")
    return dict(wire=spec(prepared), template=spec(blank_id(prepared)))
