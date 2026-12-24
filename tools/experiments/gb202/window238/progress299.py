# SPDX-License-Identifier: MIT
"""Local B57 candidate. Only reuse progress counts inside one pause loop."""
from inspect import getsource

from tools.experiments.gb202.window238 import delta291, session
from tools.experiments.gb202.window238.advance import advance


def progress299(outputs, edge, prior, progress, read):
    """Match the original all() read order, including already ready ranks."""
    paths = tuple(outputs)
    if len(paths) != 4 or len(set(paths)) != 4:
        raise ValueError("invalid progress ranks")

    def parse(raw):
        # The wait predicate never uses resumes. The audit rereads them.
        return progress(raw, {})

    for path in paths:
        state = advance(parse, prior.get(path), read(path), edge)
        prior[path] = state
        if state[4] < 2:
            return False
    return True


def worker(source):
    """Build source only. No package generation or operator invocation."""
    session._pin(source, delta291.WORKER)
    helpers = getsource(advance) + "\n\n" + getsource(progress299)
    source = session._once(source, "class Worker:\n", helpers + "\n\nclass Worker:\n")
    source = session._once(source, "            loops = ready_ns = 0\n",
                           "            loops = ready_ns = 0\n            prior299 = {}\n")
    source = session._once(source, """                if all(sum(t >= edge for t, _, _ in self.lib.verify_fleet_window._progress(
                        read_output(path), {})) >= 2 for path in self.outputs.values()):
                    break
""", """                if progress299(self.outputs.values(), edge, prior299,
                               self.lib.verify_fleet_window._progress, read_output):
                    del prior299
                    break
""")
    compile(source, "<worker299>", "exec", dont_inherit=True)
    return source
