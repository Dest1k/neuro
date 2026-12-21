# SPDX-License-Identifier: MIT
"""Offline PAIR10 candidate. Only change the schedule of existing read-only checks."""
import ast
from hashlib import sha256


def prepare(source):
    check, = [f for f in ast.parse(source).body
              if isinstance(f, ast.FunctionDef) and f.name == "history_idle"]
    text = ast.get_source_segment(source, check)
    if sha256(text.encode()).hexdigest() != "72f9e46dfaa0309fcd93d588105f189dff18702875558630fdcd9c7e3fd43f91":
        raise ValueError("unexpected history check")
    # Keep both inventory reads in order. Only the process scan overlaps them.
    start = text.index(" family=")
    end = text.index(" def workers():", start)
    listings = "".join(" " + row for row in text[start:end].splitlines(keepends=True))
    candidate = text[:start] + " def listings():\n" + listings + text[end:]
    candidate = candidate.replace("  return workers()", "  listings()\n  return workers()")
    candidate = candidate.replace("  started=time.monotonic_ns()", "  listings()\n  started=time.monotonic_ns()")
    if source.count(text) != 1 or candidate.count("  listings()") != 2:
        raise ValueError("ambiguous history check")
    result = source.replace(text, candidate)
    compile(result, "candidate", "exec")
    return result
