# SPDX-License-Identifier: MIT
"""Harden a locked body handoff without changing the issued DELTA291 build.

A delivery can finish on the wire during a fence. The verified client and
job serialize its report update with the whole permission-to-send interval.
Do not apply this edit to an unlocked or independently delivered transport.
"""
import ast

from tools.experiments.gb202.window238 import delta291, session

EXCHANGE = "3ba89bc6a1a94c1e405bb2d40964bdd83dd48dbf2bc70a32d37e0ab644c1c3cc"
ONE = "44578f7f111b35bdf22770d02a4ebd2b4b55427c71d4aadb0d719719e86326fb"

_OLD = '''    # A previous stream may finish while another is fenced. Fall back on
    # any report change. Check ALL four prefixes even in the fallback case.
    fast = frozen(report) == seal and "pipe_shutdown_ns" not in report
'''
_NEW = '''    # The outer handoff lock excludes delivery writes until this body is sent.
    # A replay can validate new output but cannot reconstruct a changed ticket.
    if frozen(report) != seal:
        raise ValueError("changed locked handoff")
    fast = "pipe_shutdown_ns" not in report
'''


def worker(source, one, job):
    """Emit an isolated candidate for the verified single-lock caller only."""
    session._pin(source, delta291.WORKER)
    session._pin(one, ONE)
    # The job embeds operation-specific data. Pin the entire exchange
    # function independently of the kit's per-operation file digest.
    exchange, = (node for node in ast.walk(ast.parse(job))
                 if isinstance(node, ast.FunctionDef) and node.name == "body_exchange")
    if exchange.decorator_list:
        raise ValueError("unexpected delivery wrapper")
    session._pin(ast.get_source_segment(job, exchange), EXCHANGE)
    out = session._once(source, _OLD, _NEW)
    compile(out, "<locked handoff>", "exec", dont_inherit=True)
    return out
