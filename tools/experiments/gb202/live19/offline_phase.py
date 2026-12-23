# SPDX-License-Identifier: MIT
"""Specialize the A31 gateway observer for a trial with no client requests."""
from hashlib import sha256
from inspect import getsource


def _after_drain(barrier, lease, row, begin, end, phase, event, proof):
    # The original Barrier already pins admissions and unknown outcomes
    # after cutoff. With zero active requests this also pins completions.
    # Keep observing the same lease through the last closed sample.
    if not barrier.observe(row, begin, end, lease):
        raise ValueError("unexpected work after drain")
    if phase in ("idle", "settled") and event is None and proof is None:
        return phase
    if phase == "idle" and event == "settled" and proof is True:
        return "settled"
    raise ValueError("unexpected transition in a request-free trial")


def adapt_phases(src: str) -> str:
    """Keep the original lock, timing, cutoff, drain and reopening code.

    The caller supplies True only after independent verification of the
    computation, accounting and idle engine. No application request is due.
    """
    if sha256(src.encode()).hexdigest() != "78d1261449517a93a0f6473442a2b4ee18518ead6080461d55928f5621fa5bc0":
        raise ValueError("unexpected gateway phase source")
    src = src.replace("from control_witness import CohortWitness\n", "")
    src = src.replace("self._cohort_plan = cohort_plan", "require(cohort_plan is None)")
    start = src.index("                    self._control = CohortWitness(")
    src = src[:start] + src[src.index('                    new = "idle"', start):]
    src = src.replace("self._control.observe(row, begin, end, event=event, proof=proof)",
                      "_after_drain(self._drain, self._lease, row, begin, end, phase, event, proof)")
    return src + "\n\n" + getsource(_after_drain)
