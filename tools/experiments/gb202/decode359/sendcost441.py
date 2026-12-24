# SPDX-License-Identifier: MIT
"""Compare two verified delivery reports without returning raw marks."""
from phasecost431 import split

_PHASES = (
    "stamp_to_start_ns",
    "start_to_sent_ns",
    "sent_to_first_content_ns",
    "first_content_to_finish_ns",
)


def _check(condition):
    if not condition:
        raise ValueError("inconsistent delivery phases")


def _delivery(inputs):
    parts = split(**inputs)
    report = inputs["report"]
    stamp = inputs["stamp_ns"]
    start = report["start_ns"]
    sent = report["sent_ns"]
    content_first = report["content_first_ns"]
    finish = report["finish_ns"]

    to_start = start - stamp
    to_sent = (
        parts["client_prep_ns"] +
        parts["http_to_100_ns"] +
        parts["from_100_to_body_ns"] +
        parts["send_ns"]
    )
    sent_to_content = parts["send_to_content_ns"]
    content_to_finish = (
        parts["delivery_ns"] + parts["to_eof_ns"] + parts["close_ns"]
    )
    total = to_start + parts["total_ns"]
    first_from_stamp = to_start + to_sent + sent_to_content
    first_from_start = to_sent + sent_to_content

    _check(to_sent == sent - start)
    _check(sent_to_content == content_first - sent)
    _check(content_to_finish == finish - content_first)
    _check(parts["total_ns"] ==
           to_sent + sent_to_content + content_to_finish)
    _check(total == finish - stamp)
    _check(total ==
           to_start + to_sent + sent_to_content + content_to_finish)
    _check(first_from_stamp == content_first - stamp)
    _check(first_from_stamp == to_start + to_sent + sent_to_content)
    _check(first_from_start == content_first - start)
    _check(first_from_start == to_sent + sent_to_content)

    return {
        "stamp_to_start_ns": to_start,
        "start_to_sent_ns": to_sent,
        "sent_to_first_content_ns": sent_to_content,
        "first_content_to_finish_ns": content_to_finish,
        "total_ns": total,
        "first_content_from_stamp_ns": first_from_stamp,
        "first_content_from_start_ns": first_from_start,
    }


def compare(obs, q):
    """Return phase durations and signed OBS minus Q differences in ns."""
    observed = _delivery(obs)
    reference = _delivery(q)

    phases = {}
    for name in _PHASES:
        obs_ns = observed[name]
        q_ns = reference[name]
        phases[name] = {
            "obs_ns": obs_ns,
            "q_ns": q_ns,
            "diff_ns": obs_ns - q_ns,
        }

    total = {
        "obs_ns": observed["total_ns"],
        "q_ns": reference["total_ns"],
        "diff_ns": observed["total_ns"] - reference["total_ns"],
    }
    first_from_stamp_diff = (
        observed["first_content_from_stamp_ns"] -
        reference["first_content_from_stamp_ns"]
    )
    first_from_start_diff = (
        observed["first_content_from_start_ns"] -
        reference["first_content_from_start_ns"]
    )

    phase_diffs = [phases[name]["diff_ns"] for name in _PHASES]
    _check(sum(phase_diffs) == total["diff_ns"])
    _check(first_from_stamp_diff == sum(phase_diffs[:3]))
    _check(first_from_start_diff == sum(phase_diffs[1:3]))

    return {
        "phases": phases,
        "total": total,
        "first_content_from_stamp_diff_ns": first_from_stamp_diff,
        "first_content_from_start_diff_ns": first_from_start_diff,
    }
