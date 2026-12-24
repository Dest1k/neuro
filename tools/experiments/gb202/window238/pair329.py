# SPDX-License-Identifier: MIT
"""Offline diagnostics and provenance changes for A53 then B64. No issue or execution."""
import ast
from pathlib import PurePosixPath
import re

from tools.experiments.gb202.window238 import mandate259, meter326, pair318, poll301, session


BASE = "86d3896168a8ee93cdddb120511ac3653611647088d8340839730e64fcbf1137"
SESSIONS = {"A": "3e22aac8507ea7c6ceb30952ead09ad55cdb08c453e662507c6dc0bfeb779905",
            "B": "a595e03ea9cb86764412b61af19e14c177815f0201a2bc09b93f7da884a98d1d"}
BUILDERS = {"A": "9ff37dc144b63f0a1ab4b5fe8f68be27ad30b81394089c4e2843c18cf41ceb55",
            "B": "5721cab8e7fcdb5a72b8a4a2f16e32b0f188ddbe2d80fe8347069193536eacf3"}
ORIGIN = "1a64eace3999222a3a036d9e49a2080af5ccae97ac7ad42270ee3a7ab25008cb"
PROOF = "28a185ccf6c430ff09824b02848440e0a5c441ea31542beb479f70f590c8ebdb"
FIRST = "d1ca5f6dcf1f8a977f0d3fcd0e776a9b90c843754d75e35ea61ddc86a76296bb"
CLOSED = "c0c7097621e984264d547a88a7b2c52e93ad94ba5d4d4605c7f86e01ad5a24ab"
WORKER = "e7a493775a6da345296e4b9afd99d014dc6262f6d22d427328d9c5671a07a6ce"


def builder(source, leg, fresh):
    """Keep the request and protections identical to PAIR318."""
    session._pin(source, BUILDERS[leg])
    def literal(name):
        value, = (ast.literal_eval(n.value) for n in ast.parse(source).body
                  if isinstance(n, ast.Assign) and getattr(n.targets[0], 'id', None) == name)
        return value

    old = literal("ORIGIN259")
    if type(fresh) is not dict or set(fresh) != set(old) or old == fresh:
        raise ValueError("need the verified new origin")
    source = session._once(source, f"ORIGIN259={old!r}\n", f"ORIGIN259={fresh!r}\n")
    if leg == "B":
        files = literal("FILES259")
        filename = "release/worker25.py"
        patch = meter326.worker(files[filename])
        session._pin(patch, WORKER)
        updated = {**files, filename: patch}
        source = session._once(source, f"FILES259={files!r}\n", f"FILES259={updated!r}\n")
    compile(source, "<offline builder329>", "exec", dont_inherit=True)
    return source


def adapt(source, leg, kit, builder_sha):
    target = PurePosixPath(kit)
    if (leg not in SESSIONS or not target.is_absolute() or ".." in target.parts
            or target.name != "astra-scale26-pair329" or not re.fullmatch("[0-9a-f]{64}", builder_sha)
            or builder_sha in BUILDERS.values()):
        raise ValueError("unexpected build or kit")
    session._pin(source, SESSIONS[leg])
    once = session._once
    old = target.parent / "astra-scale26-pair318" / leg
    s = once(source, f"v81=P({str(old)!r})", f"v81=P({str(target / leg)!r})")
    control = mandate259._CONTROL
    s = once(s, control.format(control="PAIR318", result="PAIRGAP317-RESULT1"),
             control.format(control="PAIR329", result="MATCH328-RESULT1"))
    s = once(s, "known('PAIRGAP317-RESULT1',event)", "known('MATCH328-RESULT1',event)")
    s = once(s, pair318.ORIGIN, ORIGIN)
    s = once(s, BUILDERS[leg], builder_sha)
    if s.count("'a52'") != (3 if leg == "A" else 2) or s.count("'b63'") != (0 if leg == "A" else 4):
        raise ValueError("unexpected operation references")
    s = s.replace("'a52'", "'a53'").replace("'b63'", "'b64'")
    if leg == "A":
        # B63 has its own real interval. Reject the old no-window chain.
        start = s.index("def _interval_source310(")
        end = s.index("def _prior281(", start)
        s = once(s, s[start:end], "")
        s = once(s, "    last = _interval_source312(last, cfg)\n", "")
        s = once(s, """ assert last==p/'a51' and ref is None and name=='a53'
 assert get(last/'closed.json')['no_window'] is True
""", f""" assert last==p/'b63' and ref is None and name=='a53'
 prior=_pair_read(last)
 assert sha(last/'success-evidence.json')=={PROOF!r}
 assert prior['leg']=='B' and prior['pair_ref']=='a52' and prior['pair_proof']=={FIRST!r}
 assert prior['success'] and prior['comparison_eligible'] and prior['return_ok']
 assert prior['delivery']==prior['model_requests']==prior['confirmed_exits']==2 and not prior['delivery_unknown']
 _pair_link(last,get(last/'binding.json'),p/'a52')
 end=get(last/'worker-closed.json')
 assert sha(last/'worker-closed.json')=={CLOSED!r}
 assert end['previous']==sha(last/'closed.json') and end['operation']==prior['operation']
 assert end['worker_restored'] and end['service_verified'] and end['remaining']==0
 assert end['proof']==sha(last/'worker-retire/returned.json') and (last/'worker-closed.json').read_bytes() in ledger.read_bytes()
 returned=get(last/'worker-retire/returned.json')
 assert returned['ok'] and returned['verified']['missing'] and returned['verified']['released'] and returned['verified']['independent']
 assert returned['receipt']==sha(last/'worker-retire/dispose.json')
""")
    else:
        s = once(s, poll301.WORKER, WORKER)
    anchor = " assert generation!=get(p/'a51/binding.json')['generation']\n"
    s = once(s, anchor, anchor + anchor.replace("a51/", "a52/") + anchor.replace("a51/", "b63/"))
    compile(s, "<session329>", "exec", dont_inherit=True)
    return s
