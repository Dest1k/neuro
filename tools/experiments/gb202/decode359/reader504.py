# SPDX-License-Identifier: MIT
"""Build a standalone passive reader with slice boundaries for the TP4 pilot.

Keep the spent reader484 unchanged. The new fields share its bind origin
and MONOTONIC clock. Expiry includes both transit and upstream age.
"""
from pathlib import Path
from hashlib import sha256


def build():
    raw = Path(__file__).with_name("reader484.py").read_bytes()
    if sha256(raw).hexdigest() != "500cbde076de11531a2d6f15f8587282f07888c385e32f59a17030f0fd758207":
        raise ValueError("unexpected reader source")
    src = raw.decode().replace("reader484.v1", "reader504.v1")

    def change(before, after):
        nonlocal src
        if src.count(before) != 1:
            raise ValueError("unexpected reader layout")
        src = src.replace(before, after)

    change("    outcome = \"deadline\"", """    first_received = first_iteration = indexed_expiry = None
    outcome = "deadline" """.rstrip())
    change("            if index is not None:\n                last_iteration = index",
           """            if first_received is None:
                first_received = received - origin
            if index is not None:
                if first_iteration is None:
                    first_iteration = index
                last_iteration = index""")
    change("            expiry = received + reader.ttl_ns - age",
           """            expiry = received + reader.ttl_ns - age
            if index is not None:
                indexed_expiry = expiry - origin""")
    change("                callback_runs=list(runs),",
           """                callback_runs=list(runs), ttl_ns=reader.ttl_ns,
                first_received_ns=first_received,
                last_expiry_ns=None if expiry is None else expiry - origin,
                last_indexed_expiry_ns=indexed_expiry,
                first_iteration=first_iteration, last_iteration=last_iteration,""")
    compile(src, "reader359.py", "exec")
    return src.encode()
