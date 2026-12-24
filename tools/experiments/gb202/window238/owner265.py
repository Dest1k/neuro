# SPDX-License-Identifier: MIT
"""Enrich the existing owner failure record from the rejected sample only."""


def adapt(board_text, first_fault_text):
    """Transform previously authenticated sources in memory, without loading them.

    owner_peer counts inference contexts belonging to a different rank. Anything
    not matched to a known role remains unclassified. hi is the monotonic end of
    the existing poll, independent of when the error reaches the controller.
    """
    if type(board_text) is not str or type(first_fault_text) is not str:
        raise ValueError("expected monitor and first-fault source text")
    origin = '''            if exc.args == ("thermal",):
                card = cards[exc.details["gpu"]]
                exc.details.update(temp_c=card[1], thermal_flags=card[2])
'''
    tail = '''            exc.checked_phase = mode
            raise
'''
    fields = '''_LIMITS.update(temp_c=2**32-1, thermal_flags=96)
'''
    if (board_text.count(origin + tail) != 1
            or board_text.count("    def observe(self, action, lo, hi, cards, sm, worker=None):") != 1
            or first_fault_text.count(fields) != 1
            or first_fault_text.count("for key, maximum in _LIMITS.items():") != 1
            or "owner_hi_ns" in board_text or "owner_hi_ns" in first_fault_text):
        raise ValueError("unexpected or already adapted owner diagnostics")

    report = '''            elif exc.args in (("compute owner",), ("foreign or returned compute context",),
                              ("stock context missing",)):
                try:
                    i = exc.details["gpu"]
                    owners = cards[i][3]
                    state = worker[i].state if worker is not None and i < len(worker) else {}
                    child = state.get("pid")
                    exc.details.update(
                        owner_hi_ns=hi, owner_total=len(owners),
                        owner_rank=owners.count(self.ranks[i]),
                        owner_peer=sum(p in self.ranks and p != self.ranks[i] for p in owners),
                        owner_stock=owners.count(self.stock),
                        owner_worker=owners.count(child) if child is not None else 0,
                        worker_seen=int(state.get("observed", 0) > 0),
                        worker_retiring=int(state.get("retire_ns") is not None))
                except Exception:
                    # Optional classification must never replace a monitor failure.
                    pass
'''
    # The existing NVML buffer holds at most twelve process rows per card.
    limits = '''_LIMITS.update(owner_hi_ns=2**63-1, owner_total=12, owner_rank=12, owner_peer=12,
               owner_stock=12, owner_worker=12, worker_seen=1, worker_retiring=1)
'''
    board = board_text.replace(origin + tail, origin + report + tail, 1)
    fault = first_fault_text.replace(fields, fields + limits, 1)
    compile(board, "<owner265-board>", "exec", dont_inherit=True)
    compile(fault, "<owner265-first-fault>", "exec", dont_inherit=True)
    return board, fault
