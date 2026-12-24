# SPDX-License-Identifier: MIT
"""In-memory schedule rehearsal. No deployment, manifest, grant or live inventory."""
from tools.experiments.gb202.window238 import bindings, gateway, observer, session, timing


def build(schedule, originals, *, session_source, operator_source, retire_source, gateway_bytes):
    """Produce linked texts for a single A or B operation and a separate gateway candidate.

    The guest's historical stage and identity pins are deliberately preserved.
    They cannot authorize a different deployment or a restarted service.
    """
    if type(schedule) is not timing.Timing:
        raise ValueError("one explicit schedule required")
    if set(originals) != set(bindings.REQUIRED):
        raise ValueError("expected only the source templates")
    candidate = gateway.transform(gateway_bytes)
    changed = observer.adapt(timing.adapt(originals, schedule), schedule)
    bundle = bindings.rebind(originals, changed)
    bundle["session81.py"] = session.adapt(session_source, operator_source, schedule,
                                           retire=retire_source)
    bundle["local_retire81.py"] = session.adapt_retire(retire_source, schedule)
    return bundle, candidate
