"""One controlled, already authenticated request during an existing closure.

Runs synchronously in the admission event loop. Never change the interval,
the public status schema, or ownership of an accepted request.
"""


class ControlSlot:
    def __init__(self):
        self.spent_until = 0

    def decide(self, admission, decision, *, pending, match):
        """match rechecks the local operator binding and time, without awaiting.

        Called only for a labelled control. Ordinary traffic keeps using
        Admission.decide. An open gateway cannot accept a delayed control.
        """
        interval, refusal = decision()
        if (interval is None) != (refusal is None):
            raise ValueError("inconsistent decision")
        admission.observe(interval)
        if interval is None:
            raise ValueError("control outside maintenance")
        begin, end = interval
        if (0 < begin < end and begin >= self.spent_until and not admission.live
                and pending == 0 and admission.completed + admission.unknown == admission.admitted
                and match(interval, admission.revision) is True):
            self.spent_until = end
            token = object()
            admission.live.add(token)
            admission.admitted += 1
            return token, None
        admission.refused += 1
        return None, refusal
