# SPDX-License-Identifier: MIT
"""Rebind local copies of A42/B48 texts. No origin, manifest or grant is issued."""

import ast
from hashlib import sha256

from tools.experiments.gb202.window238 import observer, timing


_JOB = "release/job.py"
_REPLY = "release/responder52.py"
_POST = "release/post.py"
_STAGE = "release/stage.inc"
_CONTROL = "controller.py"
REQUIRED = (*observer._SOURCES, *timing.PINS, _JOB, _POST, _STAGE)

# The controller, post and stage belong to the same original job. The stage
# pins the actual environment (job.expected and NEW), independent of timing.
_PINS = {
    "A": (
        "5c649bbbc965e7f06c61c6c2cdae1cb2b85f5ae8f758f0cdbf80b2982894d207",
        "0376700cd39c21043c029ab39d28bb09e561e3c73eeb17f7b79906f507c19c2b",
        "6700244540ab71154193115bfd1816f516dd15c2dc2bf20a5c2e85c43380b63b",
    ),
    "B": (
        "f404c7b50be0b44fac2010a5c726e03486b0115d4870d8b616ded13e887c58eb",
        "0e5ff7481f87a9599a68e1cd919359a20ffa40e1eb14af10df7d12317d06f42a",
        "69eccdec8f41ba48c9072dba0e6c0ed5ec687cd372765ff6942460e1b49c9dbc",
    ),
}


def _digest(text):
    return sha256(text.encode("utf-8")).hexdigest()


def _schedule(files):
    # Reconstruct only what is visible in the generated texts. The four
    # stages between cool and spend are represented by their sum alone.
    try:
        line, = (s for s in files[_JOB].splitlines() if s.startswith("EARLY58="))
        stages = ast.literal_eval(line.split("=", 1)[1])
        prep, = (s for s in files[_CONTROL].splitlines() if s.startswith("PREPARATION_US = "))
        if type(stages) is not dict or any(type(v) is not int for v in stages.values()):
            raise ValueError
        return timing.Timing(
            prepare_s=int(prep.split("=", 1)[1]) // 10**6, drain_s=stages["drain"],
            switch_s=stages["spend"] - stages["cool"], load_s=0, compile_s=0, warmup_s=0,
            trial_s=stages["client"] - stages["exchange"],
            rollback_s=stages["released"] - stages["alarm"] - 14,
            stock_s=stages["stock"] - stages["unhold"],
            verify_s=stages["report"] - stages["stock"],
        )
    except (KeyError, SyntaxError, TypeError, ValueError) as exc:
        raise ValueError("missing or malformed window schedule") from exc


def _link(source, prefix, old, new):
    anchor = prefix + repr(_digest(old))
    if source.splitlines().count(anchor) != 1 or source.count(anchor) != 1:
        raise ValueError("missing or ambiguous release digest")
    return source.replace(anchor, prefix + repr(_digest(new)), 1)


def rebind(before: dict[str, str], after: dict[str, str]) -> dict[str, str]:
    """Return texts after timing.adapt and observer.adapt with both links fixed.

    Pass both original and transformed dictionaries, including post.py and
    stage.inc. Additional entries must be identical and are passed through.
    The operator must independently bind the actual environment and inventory.
    """
    for files in (before, after):
        if (type(files) is not dict or not all(k in files for k in REQUIRED)
                or any(type(k) is not str or type(v) is not str for k, v in files.items())):
            raise ValueError("expected complete source text dictionaries")
    kind = timing.JOBS.get(_digest(before[_JOB]))
    if tuple(_digest(before[k]) for k in (_CONTROL, _POST, _STAGE)) != _PINS.get(kind):
        raise ValueError("inconsistent source package")

    # Replay only the two text adapters on authenticated templates. Reject
    # mixed deadlines, changed checks, new identities and edits to other files.
    schedule = _schedule(after)
    out = observer.adapt(timing.adapt(before, schedule), schedule)
    if out != after:
        raise ValueError("texts do not match one window schedule")
    out[_JOB] = _link(out[_JOB], "REPLY_SHA=", before[_REPLY], out[_REPLY])
    out[_POST] = _link(out[_POST], "assert __debug__ and src.resolve()==src "
                       "and hashlib.sha256(src.read_bytes()).hexdigest()==",
                       before[_JOB], out[_JOB])
    return out
