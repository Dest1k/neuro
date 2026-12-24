# SPDX-License-Identifier: MIT
"""Observe the two existing body permissions in a fresh diagnostic B release.

Keep all reads on the perf-counter clock. Nothing is written to the report
during a HOLD or the sealed-prefix check. A partial failure is not a sample.
"""
from pathlib import PurePosixPath
import re

from tools.experiments.gb202.window238 import mandate259, reverse285, session

WORKER = "6bac7c87f67f6b24a6e9922fa8688b46b567df898b833bad015a8e1f3123ed97"
SESSION = "42d75b487a2e9a38eab36d79817f205e2896a6e05bad2fab7eedeb28d71b663b"
ORIGIN = "86dbacf2d33d83154bc01b55506d34477a858c7165b09a6c70b1912c7de5cc0f"


def worker(source):
    """Add marks around existing calls. No timers, polling or new decisions."""
    session._pin(source, WORKER)
    once = session._once
    init = "        self.pipes = {}\n"
    source = once(source, init, init + "        self.fence288 = []\n")
    split = source.index("    def pause(self, t100, until, rid):")
    hand = source.index("    def still(self, rid):", split)
    tail = source.index("    def delivered(self, rid):", hand)
    pause, still = source[split:hand], source[hand:tail]

    def lock_marks(method):
        method = once(method, "        with self.lock:\n",
                      "        t0 = clock()\n        with self.lock:\n            t1 = clock()\n")
        return once(method, "            with ch.lock:\n",
                    "            t2 = clock()\n            with ch.lock:\n                t3 = clock()\n")

    pause, still = lock_marks(pause), lock_marks(still)
    pause = once(pause, "            self._ready()\n            self.bridge =",
                 "            t4 = clock()\n            self._ready()\n            t5 = clock()\n            self.bridge =")
    pause = once(pause, "            ticket = self.bridge.ticket",
                 "            t6 = clock()\n            ticket = self.bridge.ticket")
    pause = once(pause, "            while True:\n                self._ready()\n",
                 """            loops = ready_ns = 0
            while True:
                ready_start = clock()
                self._ready()
                ready_ns += clock() - ready_start
                loops += 1
""")
    pause = once(pause, "            self._audit()\n",
                 "            t7 = clock()\n            self._audit()\n            t8 = clock()\n")
    pause = once(pause, "            self.state = 'fenced'\n",
                 """            self.state = 'fenced'
            t9 = clock()
            self.fence288.append(dict(epoch=ticket.epoch, loops=loops, ready_ns=ready_ns,
                                      pause=(t0,t1,t2,t3,t4,t5,t6,t7,t8,t9)))
""")
    still = once(still, "            self._audit()\n            self._ready()\n",
                 """            t4 = clock()
            self._audit()
            t5 = clock()
            self._ready()
            t6 = clock()
""")
    # Keep now, bt and the expiry check contiguous. 'now' is the handoff mark.
    still = once(still, "            self.state = 'body'\n",
                 """            self.state = 'body'
            self.fence288[-1]['still'] = (t0,t1,t2,t3,t4,t5,t6,now)
""")
    source = source[:split] + pause + still + source[tail:]
    capture = "        self.until = clock() + 90 * NS\n"
    source = once(source, capture, capture + "        self.until288 = self.until\n")
    # Store only once the on-device work and the full replay have finished.
    # A failed run can have an incomplete prefix or no deadline yet.
    for head, indent in (("self.report['finished'] = True", 8),
                         ("self.report.update(finished=False, aborted_at=self.state, empty_group=gone)", 12)):
        line = " " * indent + head + "\n"
        source = once(source, line, line + " " * indent +
                      "self.report['probe288'] = dict(fences=self.fence288, until_ns=getattr(self,'until288',None))\n")
    compile(source, "<worker288>", "exec", dont_inherit=True)
    return source


PROBE = "93345f17f7e5581bf84a154e6b09019278fe313d66588b17a63e07652a927017"
_PRIOR = """ assert last==p/'b54' and ref is None and name=='b55'
 prior=_pair_read(last)
 assert sha(last/'success-evidence.json')=='8493076e5f9b711b03101f6991b7a260bbd8ef731dbef37d07a8dc1bc1978986'
 assert prior['leg']=='B' and prior['pair_ref']=='a45' and prior['success'] and prior['comparison_eligible']
 assert prior['delivery']==prior['model_requests']==prior['confirmed_exits']==2 and not prior['delivery_unknown']
 _pair_link(last,get(last/'binding.json'),p/'a45')
 end=get(last/'worker-closed.json')
 assert sha(last/'worker-closed.json')=='aee284fd39bebe31a157b2ee6be950e8c44411233fa0dfd783093eae94d991a1'
 assert end['previous']==sha(last/'closed.json') and end['operation']==prior['operation']
 assert end['worker_restored'] and end['service_verified'] and end['remaining']==0
 assert end['proof']==sha(last/'worker-retire/returned.json') and (last/'worker-closed.json').read_bytes() in ledger.read_bytes()
 returned=get(last/'worker-retire/returned.json')
 assert returned['ok'] and returned['verified']['missing'] and returned['verified']['released'] and returned['verified']['independent']
 assert returned['receipt']==sha(last/'worker-retire/dispose.json')
"""


def adapt(source, kit, builder_sha, worker_sha):
    """Bind the unpaired probe to the recovered origin, never to a control."""
    target = PurePosixPath(kit)
    if (not target.is_absolute() or ".." in target.parts or target.name != "astra-scale26-probe288"
            or not re.fullmatch("[0-9a-f]{64}", builder_sha) or worker_sha != PROBE):
        raise ValueError("unexpected build or kit")
    session._pin(source, SESSION)
    once = session._once
    old = target.parent / "astra-scale26-pair285" / "B"
    s = once(source, f"v81=P({str(old)!r})", f"v81=P({str(target / 'B')!r})")
    control = mandate259._CONTROL
    s = once(s, control.format(control="PAIR285", result="PAIR283-RESULT1"),
             control.format(control="PROBE288", result="PAIR285-RESULT1"))
    s = once(s, "known('PAIR283-RESULT1',event)", "known('PAIR285-RESULT1',event)")
    s = once(s, "assert (name,leg,ref)==('b54', 'B', 'a45')", "assert (name,leg,ref)==('b55', 'B', None)")
    for method in ("run", "deliver"):
        head = f"def {method}(name):\n assert name=="
        s = once(s, head + "'b54'", head + "'b55'")
    left = s.index(" origin259=", s.index("def prepare(name,leg,ref=None):"))
    right = s.index(" ids=physical_uuids(origin)", left)
    block = (f" origin259={ORIGIN!r}\n" + _PRIOR + reverse285._RETURN + reverse285._FIRST
             + " builder=v81/'build81.py'\n" + f" assert sha(builder)=={builder_sha!r}\n"
             + " ns=runpy.run_path(str(builder))\n origin=ns['ORIGIN259']\n assert origin==fresh\n")
    s = s[:left] + block + s[right:]
    anchor = " assert generation!=get(p/'a44/binding.json')['generation']\n"
    s = once(s, anchor, anchor + " assert generation!=get(p/'a45/binding.json')['generation']\n"
             + " assert generation!=get(p/'b54/binding.json')['generation']\n")
    check = "sha(f/'release/worker25.py')=="
    s = once(s, check + repr(WORKER), check + repr(PROBE))
    compile(s, "<probe288>", "exec", dont_inherit=True)
    return s


def breakdown(row, handoff_ns):
    """Split one successful fence. Use its own perf handoff, never BOOTTIME."""
    from tools.experiments.gb202.window238.fence_cost import split

    if type(row) is not dict or set(row) != {"pause", "still", "epoch", "loops", "ready_ns"}:
        raise ValueError("incomplete fence")
    if any(type(row[k]) is not int or row[k] < 0 for k in ("epoch", "loops", "ready_ns")):
        raise ValueError("invalid counters")
    if any(type(row[k]) not in (list, tuple) for k in ("pause", "still")):
        raise ValueError("missing perf marks")
    result = split(tuple(row["pause"]), tuple(row["still"]))
    if type(handoff_ns) is not int or row["still"][-1] != handoff_ns or not row["loops"]:
        raise ValueError("inconsistent handoff")
    if row["ready_ns"] > result["pause"][6]:
        raise ValueError("nested readiness exceeds progress interval")
    # These are disjoint, including the exclusive part of the progress loop.
    p, s = result["pause"], result["still"]
    parts = dict(lock=result["lock"], witness=p[1]+p[3]+s[1]+s[3],
                 ready=result["ready"]+row["ready_ns"], bridge=p[5],
                 progress=p[6]-row["ready_ns"], pause_audit=p[7], fenced=p[8],
                 between=result["between"], still_audit=s[4], group=s[6])
    if sum(parts.values()) != result["elapsed"]:
        raise ValueError("lost or duplicated time")
    return parts
