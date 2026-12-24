# SPDX-License-Identifier: MIT
"""Offline change for B59–B61. An unfinished output cannot end the HOLD wait."""
from tools.experiments.gb202.window238 import poll301, session


def _check_end(source):
    # Keep advance() first. Malformed samples and prefix changes still fail.
    # A numeric field can already parse even when its writer has more digits.
    return session._once(source, '        if state[4] < 2:\n',
                         '        if state[4] < 2 or not state[0].endswith(b"\\n"):\n')


def worker(source):
    """Return candidate source without creating a run or modifying the input."""
    session._pin(source, poll301.WORKER)
    result = _check_end(source)
    compile(result, "<worker314>", "exec", dont_inherit=True)
    return result
