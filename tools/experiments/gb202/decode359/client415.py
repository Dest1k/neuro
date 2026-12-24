# SPDX-License-Identifier: MIT
"""One LIVE19 client for the Service414 probe, using the existing HTTP transport."""
from hashlib import sha256
import json
from re import fullmatch
from time import CLOCK_BOOTTIME, clock_gettime_ns


def boot_ns():
    return clock_gettime_ns(CLOCK_BOOTTIME)


class Client:
    """One planned request. The operator ledger remains authoritative across processes.

    In a child, proxy hold and body to the operator through the existing handoff.
    The Service witness must advance in its owning process. The caller owns the
    handle until exchange takes it, then independently observes exit and checks
    service evidence. The only return value here is the transport report.
    """

    def __init__(self, entry, until_ns, marker_until_ns, *, clock=boot_ns):
        self.rid, self.digest = entry["rid"], entry["body_sha256"]
        self.until, self.marker, self.clock = until_ns, marker_until_ns, clock
        self.spent = False

    def run(self, exchange, handle, headers, payload, hold, body):
        if self.spent:
            raise ValueError("client already spent")
        self.spent = True
        rid, digest = self.rid, self.digest
        if (type(rid) is not str or not fullmatch("[0-9a-f]{32}", rid) or not int(rid, 16)
                or type(payload) is not bytes or sha256(payload).hexdigest() != digest
                or json.loads(payload).get("request_id") != rid):
            raise ValueError("unbound request")
        # The transport checks all remaining HTTP fields and parses the full 100.
        ids = [line.partition(b":")[2].strip() for line in headers.split(b"\r\n")
               if line.partition(b":")[0].lower() == b"x-request-id"]
        if ids != [rid.encode()]:
            raise ValueError("unbound header")
        start = self.clock()
        if (type(self.until) is not int or type(self.marker) is not int
                or not 0 < start < min(self.marker, self.until)):
            raise ValueError("invalid deadline")
        cut = min(self.marker, self.until)
        seen = approved = None
        active = True

        def after_continue(interim_ns):
            nonlocal seen, approved
            if (not active or seen is not None or type(interim_ns) is not int
                    or not start < interim_ns <= self.clock() < cut):
                raise ValueError("unexpected interim response")
            seen = interim_ns
            held = hold(interim_ns)
            if held is not True or self.clock() >= cut:
                raise ValueError("missing or late HOLD")
            if body(rid, held) is not True:
                raise ValueError("body denied")
            approved = self.clock()
            if approved >= cut:
                raise ValueError("late body approval")
            return True

        try:
            report = exchange(handle, headers, payload, rid, 192, self.until, after_continue,
                              marker_until_ns=self.marker, clock=self.clock)
        finally:
            active = False
        if (approved is None or report["rid"] != rid or report["body_sha256"] != digest
                or report["interim_ns"] != seen or not approved <= report["body_ns"] < cut
                or not report["body_ns"] < report["finish_ns"] < self.until):
            raise ValueError("unbound exchange")
        return report
