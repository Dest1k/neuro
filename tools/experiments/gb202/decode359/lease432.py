# SPDX-License-Identifier: MIT
"""Conservative planning deadlines in BOOTTIME nanoseconds."""

_NS_PER_S = 1_000_000_000
_LIMIT_NS = 1 << 63

_PUBLICATION_S = 4
_DRAIN_S = 30
_DIRECT_S = 270
_EARLY_RETURN_S = 270
_MODEL_PREP_S = 30
_FIRST_PHASE_S = (
    _PUBLICATION_S + _DRAIN_S + _DIRECT_S + _EARLY_RETURN_S
)

_WAKE_STRICT_S = 1
_DUE_BASE_S = 305
_DUE_STRICT_S = 1
_DEADLINE_MIN_S = 270


def _positive_int(value):
    return type(value) is int and value > 0


def schedule(*, now_ns, work_seconds, quiesce_seconds=300,
             cold_seconds=4460, slack_seconds=15):
    """Return conservative planning deadlines as integer BOOTTIME ns.

    The first-phase reserves and model preparation precede the model
    interval. The model deadline is rounded up to a whole second, then
    quiesce, cold, and slack seconds are added. Wake is one second after
    that deadline, due is one second after wake plus 305 seconds, and the
    overall deadline is the minimum due plus 270 seconds.
    """
    values = (
        now_ns, work_seconds, quiesce_seconds, cold_seconds, slack_seconds,
    )
    for value in values:
        if not _positive_int(value):
            raise ValueError("invalid schedule input")

    then_ns = now_ns + (_FIRST_PHASE_S + _MODEL_PREP_S) * _NS_PER_S
    model_end_ns = then_ns + work_seconds * _NS_PER_S
    rounded_ns = (
        (model_end_ns + _NS_PER_S - 1) // _NS_PER_S
    ) * _NS_PER_S

    model_deadline_ns = (
        rounded_ns +
        (quiesce_seconds + cold_seconds + slack_seconds) * _NS_PER_S
    )
    wake_ns = model_deadline_ns + _WAKE_STRICT_S * _NS_PER_S
    due_ns = wake_ns + (_DUE_BASE_S + _DUE_STRICT_S) * _NS_PER_S
    deadline_ns = due_ns + _DEADLINE_MIN_S * _NS_PER_S

    if any(value >= _LIMIT_NS for value in (
        model_deadline_ns, wake_ns, due_ns, deadline_ns,
    )):
        raise ValueError("63-bit overflow")

    return {
        "model_deadline_ns": model_deadline_ns,
        "wake_ns": wake_ns,
        "due_ns": due_ns,
        "deadline_ns": deadline_ns,
    }
