# SPDX-License-Identifier: MIT
"""Observe the prefix counter on the original B58 schedule of checks."""
from inspect import getsource
from pathlib import PurePosixPath
import re

from tools.experiments.gb202.window238 import delta291, mandate259, pair294, progress299, session

SESSIONS = {"B": "d15f9906d0500c706459d38512bd00b4a444b5366b5bdd5ab5197d36fe162d15",
            "A": "193ccd7effc4ee1e8ec97879e8b351157b530c6f6045e0e3e4f65f84511217e9"}
BUILDERS = {"B": "5eeb0804cb1ebad8e13ad97b7736c70256125492c6a5827b95e9277f904980f5",
            "A": "175ee7d60b1d642b9787023bfadf5c61b60768ac9d49d46fb2f95d9684b370ac"}
ORIGIN = "211117832f275b85fbd35e1ec7354c6b64387c51dba03b1b59b82c436e64714b"
PROOF = "aef38cc60349690508b5f691b2c4b3df3a58ab362dfd36b0ee5a69db3fe86eea"
CLOSED = "6f5b37c8b94eb844bdc069bbd8872d525e78d3e16b1cd4c610d8c969db406ab4"
FIRST = "a8ad966fbb14e52e8faada66f03b4f628337d51f4ff248305320cedbf379ed2c"
CANDIDATE = "f6e3f3df3458bbec77e050af4e99d25555d72590e94df715a2c6acd4f75f2e2c"


def measured301(fn, totals, now):
    """Fixed space per epoch. Keep read, parse and sleep durations disjoint."""
    def measure(*args):
        start = now()
        result = fn(*args)
        duration = now() - start
        totals[0] += 1
        totals[1] += duration
        if type(result) is bytes:
            totals[2] += len(result)
        elif type(args[0]) is bytes:
            totals[2] += len(args[0])
        return result

    return measure


def worker(source):
    source = progress299.worker(source)
    session._pin(source, CANDIDATE)
    once = session._once
    source = once(source, "class Worker:\n", getsource(measured301) + "\n\nclass Worker:\n")
    source = once(source, "        self.fence288 = []\n",
                  "        self.fence288 = []\n        self.poll301 = []\n")
    source = once(source, "            prior299 = {}\n", """            prior299 = {}
            totals = dict(epoch=ticket.epoch, read=[0,0,0], parse=[0,0,0], sleep=[0,0,0])
            self.poll301.append(totals)
            read301 = measured301(read_output, totals['read'], clock)
            parse301 = measured301(self.lib.verify_fleet_window._progress, totals['parse'], clock)
            sleep301 = measured301(time.sleep, totals['sleep'], clock)
""")
    source = once(source, "self.lib.verify_fleet_window._progress, read_output):",
                  "parse301, read301):")
    source = once(source, "                time.sleep(.005)\n            t7 = clock()",
                  "                sleep301(.005)\n            t7 = clock()")
    for n in (8, 12):
        line = " " * n + "self.report['fast291'] = self.fast291\n"
        source = once(source, "\n" + line, "\n" + line + " " * n + "self.report['poll301'] = self.poll301\n")
    compile(source, "<worker301>", "exec", dont_inherit=True)
    return source


WORKER = "26bf528292ec45eac687ef89b1cceefb1cf65ffe6d75ed4e04937a24a51bb4be"


def adapt(source, leg, kit, builder_sha):
    """Use B58 only as recovery evidence. Bind B59 and the following A48."""
    target = PurePosixPath(kit)
    if (leg not in SESSIONS or not target.is_absolute() or ".." in target.parts
            or target.name != "astra-scale26-poll301" or not re.fullmatch("[0-9a-f]{64}", builder_sha)):
        raise ValueError("unexpected build or kit")
    session._pin(source, SESSIONS[leg])
    once = session._once
    old = target.parent / "astra-scale26-pair294" / leg
    s = once(source, f"v81=P({str(old)!r})", f"v81=P({str(target / leg)!r})")
    control = mandate259._CONTROL
    s = once(s, control.format(control="PAIR294", result="DELTA291-RESULT1"),
             control.format(control="POLL301", result="REVERSE297-RESULT1"))
    s = once(s, "known('DELTA291-RESULT1',event)", "known('REVERSE297-RESULT1',event)")
    s = once(s, pair294.ORIGIN, ORIGIN)
    s = once(s, BUILDERS[leg], builder_sha)
    if leg == "B":
        before, after = ("b57", "B", None), ("b59", "B", None)
        s = once(s, "assert last==p/'b56' and ref is None and name=='b57'",
                 "assert last==p/'b58' and ref is None and name=='b59'")
        s = once(s, pair294.PROOF, PROOF)
        s = once(s, pair294.CLOSED, CLOSED)
        s = once(s, "assert prior['leg']=='B' and prior['pair_ref'] is prior['pair_proof'] is None",
                 "assert prior['leg']=='B' and prior['pair_ref']=='a47' and prior['pair_proof']==" + repr(FIRST))
        s = once(s, "_pair_link(last,get(last/'binding.json'),None)",
                 "_pair_link(last,get(last/'binding.json'),p/'a47')")
        s = once(s, delta291.WORKER, WORKER)
    else:
        before, after = ("a46", "A", "b57"), ("a48", "A", "b59")
        s = once(s, "assert ref=='b57' and name=='a46'", "assert ref=='b59' and name=='a48'")
    s = once(s, f"assert (name,leg,ref)=={before!r}", f"assert (name,leg,ref)=={after!r}")
    for method in (("run", "deliver") if leg == "B" else ("run",)):
        head = f"def {method}(name):\n assert name=="
        s = once(s, head + repr(before[0]), head + repr(after[0]))
    anchor = " assert generation!=get(p/'b56/binding.json')['generation']\n"
    s = once(s, anchor, anchor + "".join(
        f" assert generation!=get(p/'{name}/binding.json')['generation']\n"
        for name in ("b57", "a46", "a47", "b58")))
    compile(s, "<poll301>", "exec", dont_inherit=True)
    return s
