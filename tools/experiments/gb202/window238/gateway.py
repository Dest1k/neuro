# SPDX-License-Identifier: MIT
"""Build a gateway candidate in memory from the exact GATEWAY102 source."""

from hashlib import sha256


BASE_SHA256 = "a5f1a64a6afe8c89c4a350a70ff522a64c7850b45ee57aaa003a3c7d2aec26e9"
RESULT_SHA256 = "1f288701ea0025ff34cb58a656b11ba8f962cf7957d54a4b54d5595568f17ba1"


def _remove_caps(source: bytes) -> bytes:
    # Keep both the positive Retry-After check and the half-open clock test.
    for suffix in (b" <= 125:\n", b" and end - start <= 125_000_000_000:\n"):
        if source.count(suffix) != 1:
            raise ValueError("missing or ambiguous window constraint")
        source = source.replace(suffix, b":\n", 1)
    return source


def _decision(source: bytes) -> bytes:
    # Preserve the ordinary reader's interface. Admission also needs the
    # guest time used for the last observation, including at exact expiry.
    for old, new in (
        (b"def _maintenance_interval() -> tuple[int, int] | None:",
         b"def _maintenance_interval(*, stamped=False):"),
        (b"if start <= now < end:\n            return start, end",
         b"if start <= now < end:\n            return ((start, end), now) if stamped else (start, end)"),
    ):
        if source.count(old) != 1:
            raise ValueError("unexpected marker reader")
        source = source.replace(old, new, 1)
    start = source.index(b"    if current != interval:", source.index(b"def _admission_decision():"))
    end = source.index(b"    return current, response\n", start) + len(b"    return current, response\n")
    return source[:start] + b"""    if current != interval:
        message = DEFAULT_NOTICE
    # A continuous extension is still closed. The final validated read
    # supplies both the current interval and its BOOTTIME observation.
    sample = _maintenance_interval(stamped=True)
    if sample is None:
        return None, None
    latest, now = sample
    if latest != current:
        message = DEFAULT_NOTICE
    return latest, _notice_response(message, latest[1], now)
""" + source[end:]


def transform(source: bytes) -> bytes:
    """Return candidate bytes. Never import, install or execute the gateway."""
    if type(source) is not bytes or sha256(source).hexdigest() != BASE_SHA256:
        raise ValueError("unexpected gateway source")
    candidate = _decision(_remove_caps(source))
    if sha256(candidate).hexdigest() != RESULT_SHA256:
        raise ValueError("unexpected gateway result")
    compile(candidate, "<window238>", "exec", dont_inherit=True)
    return candidate
