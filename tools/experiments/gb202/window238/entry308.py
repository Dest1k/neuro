# SPDX-License-Identifier: MIT
"""Offline adapter for the next pair. Observe guest entry without renewing readiness."""
from inspect import getsource

from tools.experiments.gb202.window238 import clock306, session
from tools.experiments.gb202.window238.offcpu import offcpu


CONTROLLER = {"A": "59fff0758c68324b0b365fb81f7187d584c870f6625dce83e141b3c95e874972",
              "B": "2346c9f4259184c063909b73f0a84be16354d99eb6aa29c98f7b85e9f5ea05f6"}
STEPS = {"A": "97575004f7b16406a92543f2c9724e7d1a6ad388e055ea1b48b8beab55bfa239",
         "B": "35719617e59914d16d7c3dce0c466f9c2607cd4d9c27a94556e8fc5914fa6af8"}
# One reading before the common imports. Python startup and parsing precede it.
ENTRY = "import time\n" + getsource(clock306.sample306) + "entry308=sample306(time)\n"


def adapt(controller, steps, leg):
    """Apply after clock306.steps and before packaging, only on the two known templates."""
    if leg not in CONTROLLER:
        raise ValueError("unexpected template")
    session._pin(controller, CONTROLLER[leg])
    session._pin(steps, STEPS[leg])
    guard = "        assert len(raw.encode())<60000\n"
    controller = session._once(controller, guard,
                               f"        if step=='launch':raw={ENTRY!r}+raw\n" + guard)
    steps = session._once(steps, "else {'clock306':clock306,",
                          "else {'entry308':entry308,'clock306':clock306,")
    compile(controller, "<entry308-controller>", "exec", dont_inherit=True)
    compile(steps, "<entry308-steps>", "exec", dont_inherit=True)
    return controller, steps


def analyze(ready, record):
    """Validate all seven samples jointly. Never infer CPU time before guest entry."""
    out = clock306.analyze(ready, record)
    entry = record.get("entry308")
    if type(entry) is not list:
        raise ValueError("no guest entry clock")
    rows = (tuple(entry), *map(tuple, record["clock306"]))
    bounds = offcpu(rows)
    if entry[0] < ready["at"]:
        raise ValueError("entry predates readiness")
    phases = ("entry_to_load", *clock306.PHASES)
    out.update(to_entry_ns=entry[0]-ready["at"], entry_to_load_ns=rows[1][0]-entry[0],
               thread_ns={k: b[1]-a[1] for k, a, b in zip(phases, rows[:-1], rows[1:], strict=True)},
               off_cpu_ns=dict(zip(phases, bounds, strict=True)))
    return out
