"""One fresh accounting boundary before the second serialized HTTP 100 exchange.

The caller supplies first-client EOF/exit and zero-compute evidence. This
predicate performs no polling, admission, publication, network or hardware IO.
"""

from control_witness import CohortWitness


def between100(phases, slot, admission, interval, pending, *,
               first_exited, compute_halted):
    if first_exited is not True or compute_halted is not True:
        return False
    with phases.lock:
        control = phases._control
        if type(control) is not CohortWitness or len(control._plan) != 2:
            return False
        first = next(iter(control._plan))
        phase = phases.step()
        return (phase in ("body", "finishing")
                and control.delta == (1, 1)
                and set(control._bodies) == {first}
                and tuple(slot.spent) == (first.encode("ascii"),)
                and not admission.live
                and slot.current(admission, interval, pending))
