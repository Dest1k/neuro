# SPDX-License-Identifier: MIT
"""Rebuild the LIVE19 operator before layering the restart changes.

Input is compose422.operator() plus slot415, the B64 client and GATEWAY102
pair_wire. If the bundle lacks files417, supply its capture417 source.
The original C image and all prior releases remain untouched.
"""

from hashlib import sha256
from pathlib import Path
import runpy


_builder = runpy.run_path(str(Path(__file__).with_name("handoff425.py")))
BASE_SHA256 = "f4bbecf7f46906f08ee1d709cead77c35b38c9928781e33af5b519e440a331d5"
CAPTURE_SHA256 = "71f3f4102cc208b18403f3a6f809af6a750ac85e1dadd5c6f1de873ed8aab03d"
RESULT_SHA256 = "99ebca2a2ce65c812c01ea7226fb0b9530716bf974f772ee85cbe3c0672d2612"
OLD_TEMPORARY = "b13e700b4441561addd56f7b5693344318b7dfbe0f75360445ab0c3ceb4106d6"
TEMPORARY = "1c52065e0d20d6ab0aad1d0365350e1c823f5ab657bf662264d5f390b484cbde"


def digest(bundle):
    """Bind each module name and its exact bytes, independent of input order."""
    if type(bundle) is not dict or any(type(k) is not str or not k.isidentifier()
                                      or type(v) is not bytes for k, v in bundle.items()):
        raise ValueError("invalid source bundle")
    return sha256(b"".join(k.encode() + b"\0" + sha256(bundle[k]).digest()
                           for k in sorted(bundle))).hexdigest()


def transform(bundle: dict[str, bytes]) -> dict[str, bytes]:
    """Apply one ten-second control interval to the exact temporary operator."""
    base = digest(bundle)
    if base not in (BASE_SHA256, CAPTURE_SHA256):
        raise ValueError("unexpected operator sources")
    result = bundle.copy()

    def edit(name, old, new, count=1):
        src = result[name]
        if src.count(old.encode()) != count:
            raise ValueError("unexpected operator fragment in " + name)
        result[name] = src.replace(old.encode(), new.encode())

    for k in ("pair_wire", "client"):
        result[k] = _builder[k](bundle[k])

    # Keep the original overall exchange limit and the final second for exit.
    # Extending the marker must not extend delivery or the independent cutoff.
    edit("probe415", "marker + 17*NS", "stamp + 20*NS")
    edit("probe415", "the 3 s control", "the 10 s control")
    edit("probe415", "marker = stamp + 3*NS", "marker = stamp + 10*NS")
    edit("slot415", "stamp+3*NS", "stamp+10*NS", 2)
    edit("permit421", 'slot["at"]+3_000_000_000', 'slot["at"]+10_000_000_000', 2)
    edit("proof420", 'slot["at"] + 3*NS', 'slot["at"] + 10*NS')
    for k in ("intent421", "rollback420"):
        edit(k, 'slot["at"]+3*NS', 'slot["at"]+10*NS')
    for k in ("site415", "resident420", "bridge419"):
        edit(k, OLD_TEMPORARY, TEMPORARY)

    for name in ("probe415", "client"):
        old = sha256(bundle[name]).hexdigest()
        if base == CAPTURE_SHA256 and name == "probe415":
            old = "f69f02a6d806bc388ad5f7ee078aad75d356fb18027a78967ef171b99718d1c6"
        edit("files417", old, sha256(result[name]).hexdigest())

    if digest(result) != RESULT_SHA256:
        raise ValueError("unexpected operator result")
    for name, source in result.items():
        compile(source, name + ".py", "exec", dont_inherit=True)
    return result
