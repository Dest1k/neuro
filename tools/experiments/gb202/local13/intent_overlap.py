"""Prepare the LOCAL13 pre-handoff check in memory, before a fresh binding.

This change applies to the inventory only. It never imports a guest module,
executes a command, amends a sealed bundle or authorizes an operation.
"""
import ast
import hashlib
from textwrap import indent

_IDLE = "72f9e46dfaa0309fcd93d588105f189dff18702875558630fdcd9c7e3fd43f91"
_HANDOFF = "f4a077bb952ba5f5c12e62447bd4da4417126300d916201374708cc5b55ba1ce"


def _checked(source, tree, name, pin):
    node, = [f for f in tree.body if getattr(f, "name", None) == name]
    block = ast.get_source_segment(source, node)
    if hashlib.sha256(block.encode()).hexdigest() != pin or source.count(block) != 1:
        raise ValueError(f"unrecognized {name}")
    return block


def prepare(source):
    """Overlap the ordered service lists and archive with the process scan.

    Preserve the serial path for all other phases. Keep the existing worker
    count, first join, both time limits and final membership checks. Check the
    trial UID again after the lists because the process scan can start earlier.
    """
    tree = ast.parse(source)
    old = _checked(source, tree, "history_idle", _IDLE)
    _checked(source, tree, "handoff", _HANDOFF)
    start = old.index(" for cmd in ")
    end = old.index(" def workers():", start)
    body = old[:start] + " def lists():\n" + indent(old[start:end], " ") + old[end:]
    body = body.replace("  return workers()", "  lists()\n  return workers()")
    body = body.replace(" def read_only():\n", """ def read_only():
  lists()
  kit.cleanuid()
""")
    updated = source.replace(old, body)
    compile(updated, "<local13-candidate>", "exec")
    return updated
