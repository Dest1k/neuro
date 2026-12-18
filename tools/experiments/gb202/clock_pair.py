"""One offline CLOCKPAIR1 preview. No I/O, clock source, activation or lease.

The caller supplies the original window and PRE validators (raise on failure),
the one-use nonce and a trusted, single-exchange transport. Digest equality
detects mixed observations, not the authenticity of their origin.
"""

import hashlib
import itertools
import json
import re

from .maintenance_evidence import offset_bounds

NS = 10**9


def _encode(data):
    return json.dumps(
        data, ensure_ascii=False, allow_nan=False, separators=(",", ":"), sort_keys=True
    ).encode()


def _digest(raw):
    return hashlib.sha256(raw).hexdigest()


def _decode(raw):
    def pairs(items):
        result = dict(items)
        need(len(items) == len(result), "duplicate")
        return result

    data = json.loads(raw.decode("utf-8"), object_pairs_hook=pairs)
    _encode(data)  # Reject non-finite numbers, including overflow.
    return data


def _fields(obj, names):
    need(type(obj) is dict and obj.keys() == set(names.split()), "fields")


def _integer(x):
    return type(x) is int and x > 0


def _valid_sha(value):
    return type(value) is str and re.fullmatch("[a-f0-9]{64}", value) is not None


def _boot_id(value):
    need(type(value) is str and re.fullmatch("[a-f0-9]{32}", value), "boot")


def _pair(request, pre, entry, mark):
    # pre.t[0] is a legacy float. Bind the PRE to the exact nanoseconds too.
    return _digest(_encode([request, pre, entry, mark]))


class Unknown(Exception):
    pass


def need(ok, reason):
    if not ok:
        raise Unknown(reason)


def ns(seconds):
    # Window endpoints in the retained contract are floats or whole seconds.
    # Round deadlines down. The common start cutoff must itself be an exact ns.
    need(type(seconds) in (float, int) and seconds > 0, "window")
    a, b = seconds.as_integer_ratio()
    return a * NS // b


def sample(clock):
    # Provided monotonic pair surrounds one wall read. No synchronization assumed.
    boot = clock.boot()
    a = clock.mono_ns()
    wall = clock.wall_ns()
    z = clock.mono_ns()
    need(boot == clock.boot(), "boot")
    return [boot, a, wall, z]


def series(points, boot, begin, end):
    _boot_id(boot)
    need(type(begin) in (float, int) and begin > 0, "window")
    n, d = begin.as_integer_ratio()
    cutoff = ns(end)
    for p in points:
        need(type(p) is list and len(p) == 4 and p[0] == boot, "boot")
        _, a, t, z = p
        need(all(_integer(x) for x in (a, t, z)) and a <= z, "stamp")
        need(begin <= t / NS < end and n * NS <= t * d and t < cutoff, "window")
    for x, y in itertools.pairwise(points):
        need(x[3] <= y[1] and x[2] <= y[2], "order")
    residual = 0
    for i, x in enumerate(points):
        for y in points[i:]:
            delta = y[2] - x[2]
            residual = max(
                residual, abs(delta - (y[1] - x[3])), abs(delta - (y[3] - x[1]))
            )
    need(residual < NS // 10, "jump")
    return residual


def guest_edge(w, sent, p):
    series([p], w["boot"], w["from_vm"], w["to_vm"])
    need(
        w["first"] <= p[2] / NS < w["stop"] - 60
        and w["first"] <= sent[2] / NS < w["stop"] - 60
        and 0 < sent[2] - p[2] < 20 * NS
        and 0 < sent[2] / NS - p[2] / NS < 20,
        "outbound",
    )


def guest_preview(req, w, guest, body, *, contract):
    """Only the timing seams around wire.PRE. body represents unchanged PRE checks."""
    op, nonce, window_sha, sent = req
    need(
        op == "preview" and _valid_sha(nonce) and window_sha == _digest(_encode(w)),
        "request",
    )
    need(contract.window(w) is None, "window")
    _boot_id(sent[0])
    need(sent[0] != w["boot"], "boot")
    series([list(sent)], sent[0], w["from_j"], w["to_j"])
    entry = sample(guest)
    guest_edge(w, sent, entry)
    status = body()
    mark = sample(guest)  # same instant as pre.t, not a second RPC
    guest_edge(w, sent, mark)
    pre = {"t": [mark[2] / NS, mark[3]], "boot": mark[0], "status": status}
    need(contract.pre_ok(pre, w) is None, "pre")
    request = _digest(_encode(req))
    need(_digest(_encode(w)) == window_sha, "window_changed")
    return _encode(
        {
            "op": op,
            "nonce": nonce,
            "record": pre,
            "clock": {
                "request": request,
                "entry": entry,
                "mark": mark,
                "pair": _pair(request, pre, entry, mark),
            },
        }
    )


def observe(
    w,
    nonce,
    operator_boot,
    op_clock,
    send_once,
    certificate,
    pinned_sha,
    cap_ns,
    *,
    contract,
):
    """Observe one preview with an externally pinned budget covering both boots.

    The enclosing preview must supply its single-use nonce, authenticated source
    and independent policy. No clock interval here may authorize an effect.
    Only status=observed carries a usable diagnostic. Other results may
    include partial measurements solely to explain the rejection.
    """
    obs = {}
    try:
        original = w
        frozen = _encode(original)
        w = _decode(frozen)
        need(contract.window(w) is None, "window")
        _boot_id(operator_boot)
        _boot_id(w["boot"])
        need(w["boot"] != operator_boot, "boot")
        need(
            w["first"] <= w["from_vm"] == w["from_j"] - 20 < w["to_vm"] == w["to_j"],
            "window",
        )
        need(
            0 < w["to_j"] - w["from_j"] <= 40
            and w["to_vm"] + 80 < w["stop"] <= w["reserve"] - 150,
            "window",
        )
        need(_valid_sha(nonce), "nonce")
        window_sha = _digest(frozen)
        sent = sample(op_clock)  # remote: before building the local= prefix
        series([sent], operator_boot, w["from_j"], w["to_j"])
        req = ("preview", nonce, window_sha, tuple(sent))
        request = _digest(_encode(req))
        raw = send_once(req, 22)
        received = sample(op_clock)  # immediately after the same call
        need(type(raw) is bytes and 0 < len(raw) < 16384, "frame")
        msg = _decode(raw)
        _fields(msg, "op nonce record clock")
        meta = msg["clock"]
        _fields(meta, "request entry mark pair")
        need(
            msg["op"] == "preview"
            and msg["nonce"] == nonce
            and meta["request"] == request
            and _encode(original) == frozen,
            "foreign",
        )
        pre = msg["record"]
        need(contract.pre_ok(pre, w) is None, "pre")
        finished = sample(op_clock)  # preserve the post-validation boundary as well
        entry, mark = meta["entry"], meta["mark"]
        j = series([sent, received, finished], operator_boot, w["from_j"], w["to_j"])
        v = series([entry, mark], w["boot"], w["from_vm"], w["to_vm"])
        need(
            pre["boot"] == w["boot"]
            and _encode(pre["t"]) == _encode([mark[2] / NS, mark[3]])
            and meta["pair"] == _pair(request, pre, entry, mark),
            "unpaired",
        )
        need(received[3] - sent[1] < 22 * NS, "late")
        for p in (entry, mark):
            guest_edge(w, sent, p)
        need(
            w["first"] <= sent[2] / NS < w["stop"] - 60
            and 0 < finished[2] / NS - pre["t"][0] < 20,
            "inbound",
        )
        obs = {
            "request": request,
            "window": window_sha,
            "reply": _digest(raw),
            "pre": _digest(_encode(pre)),
            "operator": [sent, received, finished],
            "guest": [entry, mark],
        }
        # Neither the source pin nor its allowed cap comes from the response.
        packed = _encode(certificate)
        need(_valid_sha(pinned_sha) and _digest(packed) == pinned_sha, "uncertainty")
        c = _decode(packed)
        _fields(c, "source operator guest ns")
        u = c["ns"]
        need(
            _valid_sha(c["source"])
            and _integer(u)
            and _integer(cap_ns)
            and u <= cap_ns,
            "uncertainty",
        )
        for key, a, z in [("operator", sent, finished), ("guest", entry, mark)]:
            need(type(c[key]) is list and len(c[key]) == 3, "coverage")
            boot, lo, hi = c[key]
            need(
                boot == a[0]
                and _integer(lo)
                and _integer(hi)
                and lo <= a[1] <= z[3] <= hi,
                "coverage",
            )
        need(
            j + v <= u and mark[3] - entry[1] <= received[1] - sent[3] + u,
            "inconsistent",
        )
        bounds = offset_bounds(
            sent_ns=sent[2],
            guest_ns=mark[2],
            received_ns=received[2],
            uncertainty_ns=u,
            same_boot=True,
            stable_clocks=True,
        )
        need(bounds is not None, "uncertainty")
        obs.update(
            budget_sha=pinned_sha,
            uncertainty_ns=u,
            interval_ns=[bounds.lower_ns, bounds.upper_ns],
        )
        need(bounds.inside_interval, "outside")
        # The post-validation reading is later than received. It cannot narrow
        # the bound at receipt. Check both one-way guards separately, with error.
        for delta in (sent[2] - entry[2], sent[2] - mark[2], finished[2] - mark[2]):
            need(u < delta < 20 * NS - u, "edge")
        # Worst-case declared VM start edge. Keep both fixed 20 s guards and
        # all 150 s of recovery. No extrapolation of preview offset to a later ARM.
        edge = ns(w["to_vm"])
        num, den = w["to_vm"].as_integer_ratio()
        need(edge * den == num * NS, "precision")
        # Observations close enough to straddle the preview window under
        # the certified error are inconclusive even when the raw stamps fit.
        for first, last_read, start in (
            (sent, finished, w["from_j"]),
            (entry, mark, w["from_vm"]),
        ):
            n, d = start.as_integer_ratio()
            need(
                (first[2] - u) * d >= n * NS and last_read[2] + u < edge, "window_edge"
            )
        last = finished[2]
        slack = {
            "active": ns(w["stop"]) - edge - 80 * NS - u,
            "recovery": ns(w["reserve"]) - edge - 230 * NS - u,
            "remaining_to_stop": ns(w["stop"]) - last - u,
            "remaining_to_reserve": ns(w["reserve"]) - last - u,
        }
        obs["margin_ns"] = slack
        need(min(slack.values()) > 0, "reserve")
        need(_encode(original) == frozen == _encode(w), "window_changed")
        return {"status": "observed", "evidence": obs}
    except Unknown as exc:
        return {"status": "indeterminate", "reason": exc.args[0], "evidence": obs}
    except (
        ValueError,
        TypeError,
        LookupError,
        ArithmeticError,
        OSError,
        RuntimeError,
        AttributeError,
    ):
        return {"status": "indeterminate", "reason": "invalid_or_lost", "evidence": obs}
