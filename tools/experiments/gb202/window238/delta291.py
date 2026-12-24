# SPDX-License-Identifier: MIT
"""One-use extension of a checked HOLD inside a single body permission."""
from inspect import getsource
from pathlib import PurePosixPath
import re
from types import SimpleNamespace

from tools.experiments.gb202.window238 import fence288, mandate259, session


def refresh291(root, report, now, checkpoint, audit):
    """Reuse the original resume verifier only for an unchanged closed prefix."""
    seal, captured = checkpoint
    phase = report["phases"][-1]
    if (phase["name"] != "warm_hold" or now < phase["last_ns"]
            or set(captured) != set(report["drain_generations"])
            or set(captured) != {str(d) for d in report["devices"]} or len(captured) != 4):
        raise ValueError("unbound body evidence")
    # A previous stream may finish while another is fenced. Fall back on
    # any report change. Check ALL four prefixes even in the fallback case.
    fast = frozen(report) == seal and "pipe_shutdown_ns" not in report
    snapshots = {}
    for key, (prefix, _, _) in captured.items():
        path = root / key / "output"
        raw = snapshots[path] = audit._read_output(path)
        if not raw.startswith(prefix):
            raise ValueError("rewritten body evidence")
        if (not prefix.endswith(b"\n") or
                not re.fullmatch(rb"(?:NPROG1 [0-9]{1,19} [0-9]{1,19} 0\n)*", raw[len(prefix):])):
            fast = False
    if fast:
        # extend rechecks the seal, pre-read boundary rows, every appended
        # sample, grid, monotonicity and coverage through the new endpoint.
        view = SimpleNamespace(_read_output=snapshots.__getitem__,
                               FleetGeometry=audit.FleetGeometry, _progress=audit._progress)
        extend(root, report, now, checkpoint, view)
    phase["last_ns"] = now
    if not fast:
        checked = {}
        audit._audit(root, report, capture=checked)
        if set(checked) != set(captured) or any(
                not checked[key][0].startswith(snapshots[root / key / "output"]) for key in captured):
            raise ValueError("rewritten replay evidence")
    return fast


def worker(source):
    """Change only the repeated audit. Preserve the final reader and all gates."""
    session._pin(source, fence288.PROBE)
    once = session._once
    source = once(source, "class Worker:\n", getsource(refresh291) + "\n\nclass Worker:\n")
    source = once(source, "        self.fence288 = []\n",
                  "        self.fence288 = []\n        self.fast291 = []\n        self.once291 = None\n")
    source = once(source, "            t7 = clock()\n            self._audit()\n",
                  """            t7 = clock()
            need(self.once291 is None, 'unspent checkpoint')
            captured = {}
            self.phases[-1]['last_ns'] = clock()
            self.lib.bench_resident_loopback._audit(self.root, self.report, capture=captured)
            self.once291 = (ticket, (frozen(self.report), captured))
""")
    source = once(source, "            t4 = clock()\n            self._audit()\n",
                  """            t4 = clock()
            ticket, checkpoint = self.once291
            self.once291 = None
            need(ticket is self.bridge.ticket, 'unbound checkpoint')
            fast = refresh291(self.root, self.report, clock(), checkpoint, self.lib.bench_resident_loopback)
            self.fast291.append((ticket.epoch, fast))
""")
    for flag in ("self.report['finished'] = True", "self.report.update(finished=False, aborted_at=self.state, empty_group=gone)"):
        spaces = " " * (8 if flag.startswith("self.report[") else 12)
        source = once(source, spaces + flag + "\n", spaces + flag + "\n" +
                      spaces + "self.report['fast291'] = self.fast291\n")
    compile(source, "<worker291>", "exec", dont_inherit=True)
    return source


SESSION = "0855aadaa69745e663ee29a1b81e865492f2eb57d5e56097291f84a67ab82451"
ORIGIN = "98aa741f5947668e9b0a9ef3a4909308a610fca6e25eab65fea364b68b4bf889"
WORKER = "41d1e7253038b886e896ce9ee909266831f73ced445c986e3b265bf16e528d0a"


def adapt(source, kit, builder_sha, worker_sha):
    """Prepare a fresh, unpaired B56 after verified retirement of B55."""
    target = PurePosixPath(kit)
    if (not target.is_absolute() or ".." in target.parts or target.name != "astra-scale26-delta291"
            or not re.fullmatch("[0-9a-f]{64}", builder_sha) or worker_sha != WORKER):
        raise ValueError("unexpected build or kit")
    session._pin(source, SESSION)
    once = session._once
    old = target.parent / "astra-scale26-probe288" / "B"
    s = once(source, f"v81=P({str(old)!r})", f"v81=P({str(target / 'B')!r})")
    control = mandate259._CONTROL
    s = once(s, control.format(control="PROBE288", result="PAIR285-RESULT1"),
             control.format(control="DELTA291", result="PROBE288-RESULT1"))
    s = once(s, "known('PAIR285-RESULT1',event)", "known('PROBE288-RESULT1',event)")
    s = once(s, "assert (name,leg,ref)==('b55', 'B', None)", "assert (name,leg,ref)==('b56', 'B', None)")
    for method in ("run", "deliver"):
        head = f"def {method}(name):\n assert name=="
        s = once(s, head + "'b55'", head + "'b56'")
    s = once(s, f" origin259={fence288.ORIGIN!r}", f" origin259={ORIGIN!r}")
    s = once(s, fence288._PRIOR, """ assert last==p/'b55' and ref is None and name=='b56'
 prior=_pair_read(last)
 assert sha(last/'success-evidence.json')=='5e38cb03f0140eb77df8beb5aec3c526ac374652d58d229b726b72178a462ecb'
 assert prior['leg']=='B' and prior['pair_ref'] is prior['pair_proof'] is None
 assert prior['success'] and prior['comparison_eligible'] and prior['return_ok']
 assert prior['delivery']==prior['model_requests']==prior['confirmed_exits']==2 and not prior['delivery_unknown']
 _pair_link(last,get(last/'binding.json'),None)
 end=get(last/'worker-closed.json')
 assert sha(last/'worker-closed.json')=='dfc4c65fec32971c7af7d914c4a372017dd37e1eaa665f27f803a68a37fe24a5'
""" + fence288._PRIOR[fence288._PRIOR.index(" assert end['previous']"):])
    s = once(s, " assert sha(builder)=='d66258e5ca7b503f1923c7a5143aa756ea5b51ee2a58a2b537a323910f7b4976'",
             f" assert sha(builder)=={builder_sha!r}")
    anchor = " assert generation!=get(p/'b54/binding.json')['generation']\n"
    s = once(s, anchor, anchor + " assert generation!=get(p/'b55/binding.json')['generation']\n")
    check = "sha(f/'release/worker25.py')=="
    s = once(s, check + repr(fence288.PROBE), check + repr(WORKER))
    compile(s, "<delta291>", "exec", dont_inherit=True)
    return s
