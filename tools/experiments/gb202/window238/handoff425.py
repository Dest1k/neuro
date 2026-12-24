# SPDX-License-Identifier: MIT
"""Build matched LIVE19 sources in memory for the ten-second handoff.

The operator supplies the original, absolute BOOTTIME marker to the child.
The client checks the maximum remaining time and never renews that marker.
"""

from hashlib import sha256


HANDOFF_NS = 10_000_000_000


def _extend(source: bytes, before: str, after: str, origin: bytes, count: int) -> bytes:
    if type(source) is not bytes or sha256(source).hexdigest() != before:
        raise ValueError("unexpected LIVE19 source")
    old = origin + b" + 3_000_000_000"
    if source.count(old) != count:
        raise ValueError("unexpected LIVE19 deadline count")
    result = source.replace(old, origin + f" + {HANDOFF_NS:_}".encode("ascii"))
    if sha256(result).hexdigest() != after:
        raise ValueError("unexpected LIVE19 result")
    compile(result, "<handoff425>", "exec", dont_inherit=True)
    return result


def gateway(source: bytes) -> bytes:
    """Accept only the temporary ABORT420 image. Preserve the C return target."""
    return _extend(source,
                   "b13e700b4441561addd56f7b5693344318b7dfbe0f75360445ab0c3ceb4106d6",
                   "1c52065e0d20d6ab0aad1d0365350e1c823f5ab657bf662264d5f390b484cbde",
                   b"stamp", 3)


def pair_wire(source: bytes) -> bytes:
    """Require the whole marker interval to fit inside the maintenance window."""
    return _extend(source,
                   "f4b42346977ed450eda83566d08281f1d9449e0c863d27fd6f9adeb7ed8c1267",
                   "f2d08f6f03fd511a9e0df43a28db6a419b345c0a59e0d106492f72e89eb2da15",
                   b"stamp", 1)


def client(source: bytes) -> bytes:
    """Allow the B64 transport to use the same deadline through body send."""
    return _extend(source,
                   "7011f4031159ccc8150ce6b69e4edc0d41c32f0fe8c224c2b97cc6edae4ab5d6",
                   "cbcd806e60c948a3ee2399ef312e77a5b9068b109fba0ad115643fcd11cc71b6",
                   b"start", 1)
