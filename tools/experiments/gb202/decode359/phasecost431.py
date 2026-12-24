# SPDX-License-Identifier: MIT
"""Split one LIVE19 delivery report into disjoint BOOTTIME phases."""

_FIELDS = (
    "start_ns",
    "headers_sent_ns",
    "interim_ns",
    "body_ns",
    "sent_ns",
    "content_first_ns",
    "content_last_ns",
    "eof_ns",
    "finish_ns",
)
_MARKER_STEP_NS = 10**10


def _positive_int(value):
    return type(value) is int and value > 0


def split(report, *, stamp_ns, marker_ns):
    """Return phase durations, total, and send-completion-to-marker reserve in ns.

    All report marks are positive integers in BOOTTIME order. Only
    content_first_ns and content_last_ns may be equal. The marker is
    exactly stamp_ns + 10**10, sent_ns must precede it strictly, and
    generation after sending may cross it.
    """
    if type(report) is not dict:
        raise ValueError("invalid report")
    if not (_positive_int(stamp_ns) and _positive_int(marker_ns)):
        raise ValueError("invalid clock")
    if marker_ns != stamp_ns + _MARKER_STEP_NS:
        raise ValueError("invalid marker")

    values = {}
    for name in _FIELDS:
        if name not in report:
            raise ValueError("invalid report")
        value = report[name]
        if not _positive_int(value):
            raise ValueError("invalid report")
        values[name] = value

    start = values["start_ns"]
    headers = values["headers_sent_ns"]
    interim = values["interim_ns"]
    body = values["body_ns"]
    sent = values["sent_ns"]
    content_first = values["content_first_ns"]
    content_last = values["content_last_ns"]
    eof = values["eof_ns"]
    finish = values["finish_ns"]

    if stamp_ns > start:
        raise ValueError("invalid stamp")
    if not (start < headers < interim < body < sent <
            content_first <= content_last < eof < finish):
        raise ValueError("invalid order")
    if sent >= marker_ns:
        raise ValueError("invalid marker")

    # Delivery time begins with the HTTP client, not slot publication.
    client_prep = headers - start
    http_to_100 = interim - headers
    from_100_to_body = body - interim
    send = sent - body
    send_to_content = content_first - sent
    delivery = content_last - content_first
    to_eof = eof - content_last
    close = finish - eof
    total = (
        client_prep + http_to_100 + from_100_to_body + send +
        send_to_content + delivery + to_eof + close
    )

    return {
        "client_prep_ns": client_prep,
        "http_to_100_ns": http_to_100,
        "from_100_to_body_ns": from_100_to_body,
        "send_ns": send,
        "send_to_content_ns": send_to_content,
        "delivery_ns": delivery,
        "to_eof_ns": to_eof,
        "close_ns": close,
        "total_ns": total,
        "marker_reserve_ns": marker_ns - sent,
    }
