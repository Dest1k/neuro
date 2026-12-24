# SPDX-License-Identifier: MIT
"""Plan the AB crossover from the sealed BA release. No operator entry points run."""
from pathlib import PurePosixPath
import re

from tools.experiments.gb202.window238 import mandate259, session


SOURCES = {
    "A": "afedc4fecfebd2a53332f321c2fc519eb0ca0630a1615cec2bc9cbfc10b665ea",
    "B": "a0fb476ad77a3972e3cb027215709f6b641e68f0357365c2344466c9d13e3b58",
}
ORIGIN = "d223a99663763d432e3be28099d4c1da14102cb7229964092055d3230e32722e"

# A44 closed the prior pair. It is an origin only, never the control for B54.
_CONTROL = """ assert last==p/'a44' and ref is None and name=='a45'
 prior=_pair_read(last)
 assert sha(last/'success-evidence.json')=='bb7a143db500a31dbd3b256fc9e3be21eb8a8999e24c662e7480e5fd1a450705'
 assert prior['leg']=='A' and prior['pair_ref']=='b53' and prior['success'] and prior['comparison_eligible']
 assert prior['delivery']==prior['model_requests']==prior['confirmed_exits']==2 and not prior['delivery_unknown']
 _pair_link(last,get(last/'binding.json'),p/'b53')
"""
_WORKER = """ assert ref=='a45' and name=='b54' and last==p/ref
 aa=_pair_reference(ref,leg)
 assert aa['leg']=='A' and aa['confirmed_exits']==2 and not aa['delivery_unknown']
 pair_proof=sha(last/'success-evidence.json')
"""
_RETURN = """ intent=last/'retire/slot.intent.json'
 slot285=get(last/'retire/slot.closed.json')
 assert sha(intent)==slot285['intent'] and slot285['remaining']==0
 assert slot285['service_available'] and slot285['slot_released']
 config_origin=sha(last/'retire/verify.json')
 assert config_origin==get(intent)['return_check']
 verified=get(last/'retire/verify.json')['data']
 assert verified['http']==[200,200,401] and verified['missing'] and verified['protections'] and verified['released']
 assert verified['ok'] and verified['independent'] and verified['final']==get(last/'closed.json')['final_gateway']
"""
_FIRST = """ assert config_origin==origin259
 fresh=cfg_new(last)
 previous=verified=restored=pair_proof=None
"""
_SECOND = """ restored=get(last/'preserved/restored.json')
 prior,_,saved,_=load_release(last)
 previous=saved.cfg
 assert prior['config_origin']==origin259 and prior['operation']==aa['operation']
 assert previous['generation252']==aa['generation'] and 'uuid' not in previous and 'worker_generation' not in previous
"""


def adapt(source, leg, kit, builder_sha):
    """Reuse the two independent timers and identical guest sources."""
    target = PurePosixPath(kit)
    if (leg not in SOURCES or not target.is_absolute() or ".." in target.parts
            or target.name != "astra-scale26-pair285" or not re.fullmatch("[0-9a-f]{64}", builder_sha)):
        raise ValueError("unexpected build or kit")
    session._pin(source, SOURCES[leg])
    once = session._once
    old = target.parent / "astra-scale26-pair283" / leg
    s = once(source, f"v81=P({str(old)!r})", f"v81=P({str(target / leg)!r})")
    control = mandate259._CONTROL
    s = once(s, control.format(control="PAIR283", result="PAIR278-RESULT1"),
             control.format(control="PAIR285", result="PAIR283-RESULT1"))
    s = once(s, "known('PAIR278-RESULT1',event)", "known('PAIR283-RESULT1',event)")
    if leg == "B":
        left = s.index("def _prebody281(")
        s = s[:left] + s[s.index("def prepare(name,leg,ref=None):", left):]
        before, after = ("b53", "B", None), ("b54", "B", "a45")
        s = once(s, "def deliver(name):\n assert name=='b53'", "def deliver(name):\n assert name=='b54'")
    else:
        before, after = ("a44", "A", "b53"), ("a45", "A", None)
    s = once(s, f"assert (name,leg,ref)=={before!r}", f"assert (name,leg,ref)=={after!r}")
    s = once(s, f"def run(name):\n assert name=={before[0]!r}",
             f"def run(name):\n assert name=={after[0]!r}")
    # The source pin covers the entire replaced block, including the old builder pin.
    left = s.index(" origin259=", s.index("def prepare(name,leg,ref=None):"))
    right = s.index(" ids=physical_uuids(origin)", left)
    block = (f" origin259={ORIGIN!r}\n" + (_CONTROL if leg == "A" else _WORKER) + _RETURN
             + (_FIRST if leg == "A" else _SECOND) + " builder=v81/'build81.py'\n"
             + f" assert sha(builder)=={builder_sha!r}\n"
             + " ns=runpy.run_path(str(builder))\n origin=ns['ORIGIN259']\n")
    if leg == "A":
        block += " assert origin==fresh\n"
    s = s[:left] + block + s[right:]
    anchor = " assert generation!=get(p/'a43/binding.json')['generation']\n"
    s = once(s, anchor, anchor + " assert generation!=get(p/'b53/binding.json')['generation']\n"
             + " assert generation!=get(p/'a44/binding.json')['generation']\n")
    compile(s, "<crossover>", "exec", dont_inherit=True)
    return s
