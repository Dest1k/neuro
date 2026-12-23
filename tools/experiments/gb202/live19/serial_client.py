"""Use the existing one-request transport for one position of a serial pair.

The operator owns the two spent slots, their order, and all service checks.
The child supplies the actual RID and wire hash after a successful exchange.
This adapter cannot issue, authorize, retry or resume a request.
"""
from hashlib import sha256

from control_witness import delivered


def serial_request(request, sock, headers, body, rid, until, deadline, authorize,
                   protect, record, still, *, plan, position):
    """Call one.request once, preserving a separate outcome for each client.

    The caller owns sock until the transport takes ownership. An exception
    with no child report is an unknown delivery outcome, even after EOF.
    """
    if type(position) is not int or position not in (1, 2) or len(plan.entries) != 2:
        raise ValueError("expected position 1 or 2 in a serial pair")
    entry = tuple(plan.entries.values())[position - 1]
    if (rid != entry["rid"] or type(body) is not bytes
            or sha256(body).hexdigest() != entry["body_sha256"]):
        raise ValueError("unexpected wire request")

    prefix = f"client-{position}-"
    attempted = False
    accepted = None

    def outcome(name, **fields):
        nonlocal attempted, accepted
        if attempted or name not in ("client-exited", "client-fault"):
            raise ValueError("unexpected client outcome")
        if name == "client-exited":
            if type(fields.get("code")) is not int or fields["code"] != 0:
                raise ValueError("client exit failed")
            delivered(fields.get("report"), entry)
        # A write can succeed before the caller learns its outcome.
        attempted = True
        record(prefix + name.removeprefix("client-"), rid=rid, **fields)
        if name == "client-exited":
            accepted = fields["report"]

    try:
        row = request(sock, headers, body, rid, until, deadline, authorize,
                      protect, outcome, still)
        if accepted is None or row is not accepted:
            raise ValueError("unconfirmed client result")
        return row
    except Exception:
        if not attempted:
            record(prefix + "unknown", rid=rid)
        raise
