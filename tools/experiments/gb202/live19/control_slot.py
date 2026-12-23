"""One fixed set of authenticated controls in an existing maintenance window.

The operator binds up to eight distinct request IDs before the first admission.
All decisions run synchronously in the gateway event loop. The ordinary
admission path and its aggregate status schema stay unchanged.
"""


class ControlSlot:
    def __init__(self):
        self.spent_until = self.base = self.unknown = 0
        self.window = self.marker = None
        self.spent = {}  # Retain spent IDs through delivery. Only live tokens can send.
        self.failed = False

    def current(self, admission, interval, pending):
        return (not self.failed and self.window == (interval, admission.revision)
                and pending == 0 and admission.unknown == self.unknown
                and admission.admitted == self.base + len(self.spent)
                and admission.live.issubset(self.spent.values())
                and admission.completed + admission.unknown + len(admission.live) == admission.admitted)

    def serial_match(self, admission, interval, plan, rid, binding):
        """Adapt the existing verified per-request binding inside decide().

        The handler retains that exact binding for both body checks. Only the
        immutable CohortPlan is shared. No deadline or body digest is renewed.
        """
        if binding is None or binding[0] != interval or admission.live:
            return None
        marker = tuple(plan.entries.items())
        position = 0 if interval[0] >= self.spent_until else len(self.spent)
        if len(marker) != 2 or position >= len(marker):
            return None
        expected, entry = marker[position]
        if rid != expected.encode("ascii") or binding[2] != entry["body_sha256"].encode("ascii"):
            return None
        return marker, rid

    def decide(self, admission, decision, *, pending, match):
        """match authenticates the whole set and returns (marker, RID) without awaiting.

        Legacy True consumes a single slot. Only a labelled, authenticated
        control may call this method. Ordinary users still use Admission.decide.
        """
        interval, refusal = decision()
        if (interval is None) != (refusal is None):
            raise ValueError("inconsistent decision")
        admission.observe(interval)
        if interval is None:
            raise ValueError("control outside maintenance")
        begin, end = interval
        first = (0 < begin < end and begin >= self.spent_until and not admission.live
                 and pending == 0 and admission.completed + admission.unknown == admission.admitted)
        if first or self.current(admission, interval, pending):
            bound = match(interval, admission.revision)
            if bound is True and first:
                bound = object(), b"single"
            if (isinstance(bound, tuple) and len(bound) == 2 and bound[0] is not None
                    and type(bound[1]) is bytes and bound[1]):
                marker, rid = bound
                if first:
                    self.spent_until = end
                    self.window = interval, admission.revision
                    self.marker = marker
                    self.base, self.unknown = admission.admitted, admission.unknown
                    self.spent.clear()
                    self.failed = False
                if marker != self.marker:
                    self.failed = True
                elif rid not in self.spent and len(self.spent) < 8:
                    token = object()
                    self.spent[rid] = token
                    admission.live.add(token)
                    admission.admitted += 1
                    return token, None
        admission.refused += 1
        return None, refusal
