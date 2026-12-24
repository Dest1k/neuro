# SPDX-License-Identifier: MIT
"""Specialize W32 prepare in memory. All session entry points remain dormant."""
import ast
from hashlib import sha256
import re

from tools.experiments.gb202.window238 import pair249, session


# Source pin of just the original function, independent of the two schedules.
_PREPARE = "e8200a2e31b77d10259f560d23c2762f29374d42997f2f1baba0e58018ab9ced"
_OLD_ORIGIN = ("config_origin=sha(last/('cfg-after.json' if last.name=='g01' else "
               "'retire/handoff.json' if last.name=='a04' else 'retire/verify.json'))")


_B = """ assert last==p/'g03' and ref is None
 config_origin=sha(p/'clear247/state.json')
 assert config_origin==origin259
 state=get(p/'clear247/state.json')
 close=get(last/'closed.json')
 assert close['leg']=='G' and close['committed'] and close['service_verified'] and close['slot_released']
 assert close['spent'] and not close['grant'] and state['operation']==close['operation']
 assert state['ledger']==sha(ledger) and state['authority']==get(last/'issued.json')['control']
 assert close['proof']==sha(last/'issue/confirmed.json')
 returned=get(last/'issue/confirmed.json')
 assert returned['committed'] and returned['restored'] and returned['clean']
 assert sha(last/'issue/clean.json')==get(last/'retire/slot.closed.json')['return_check']
 clean=get(last/'issue/clean.json')['data']
 assert clean['clean'] and clean['committed'] and clean['health']==[200,200,401] and clean['protection']
 assert state['cfg']['app_hash']==clean['returned']['digest']==close['installed']
 assert state['cfg']['APPGEN']==clean['rows']['committed']['generation']
 assert state['cfg']['PROXY']==clean['rows']['committed']['pid']
 previous=verified=restored=pair_proof=None
"""

_A = """ assert ref==last.name and p/ref==last
 aa=_pair_reference(ref,leg)
 assert aa['leg']=='B'
 pair_proof=sha(last/'success-evidence.json')
 intent=last/'retire/slot.intent.json'
 assert sha(intent)==get(last/'retire/slot.closed.json')['intent']
 config_origin=sha(last/'retire/verify.json')
 assert config_origin==get(intent)['return_check']
 verified=get(last/'retire/verify.json')['data']
 assert verified['http']==[200,200,401] and verified['missing'] and verified['protections'] and verified['released']
 assert verified['ok'] and verified['final']==get(last/'closed.json')['final_gateway']
 restored=get(last/'preserved/restored.json')
 prior,_,saved,_=load_release(last)
 previous=saved.cfg
 assert prior['config_origin']==origin259 and prior['operation']==aa['operation']
 assert previous['generation252']==aa['generation']==previous['worker_generation']
"""

_MATCH = """ assert all(origin[k]==v for k,v in state['cfg'].items())
 assert all(origin[k]==state[k] for k in ('stock','birth','miner','runtime','gateway_birth','protection'))
 assert origin['last_seen']==origin['floor']==state['floor']
"""


_B50 = """ assert last==p/'b49' and ref is None and name=='b50'
 close=get(last/'closed.json')
 assert close['leg']=='B' and close['no_window'] is True
 config_origin=sha(last/'retire/verify.json')
 assert config_origin==origin259
 fresh=cfg_new(last)
 previous=verified=restored=pair_proof=None
"""
_A43 = """ assert ref=='b50' and name=='a43'
"""


_B51 = """ assert last==p/'b50' and ref is None and name=='b51'
 aborted=_pair_read(last)
 close=get(last/'closed.json')
 assert close['proof']==sha(last/'prelaunch-evidence.json') and not close.get('no_window')
 assert aborted['leg']=='B' and aborted['pair_ref'] is aborted['pair_proof'] is None
 assert aborted['hardware_trial'] and not aborted['success'] and not aborted['comparison_eligible']
 assert not aborted['delivery_unknown'] and aborted['model_requests']==aborted['delivery']==aborted['confirmed_exits']==2
 intent=last/'retire/slot.intent.json'
 assert sha(intent)==get(last/'retire/slot.closed.json')['intent']
 config_origin=sha(last/'retire/verify.json')
 assert config_origin==origin259==get(intent)['return_check']
 recovery=get(last/'retire/verify.json')['data']
 assert recovery['independent'] and recovery['final']==close['final_gateway'] and recovery['final']['open']
 end=get(last/'worker-closed.json')
 assert end['previous']==sha(last/'closed.json') and end['operation']==aborted['operation']
 assert end['worker_restored'] and end['service_verified'] and end['remaining']==0
 assert end['proof']==sha(last/'worker-retire/returned.json') and (last/'worker-closed.json').read_bytes() in ledger.read_bytes()
 returned=get(last/'worker-retire/returned.json')
 assert returned['ok'] and all(returned['verified'][k] for k in ('missing','released','independent'))
 assert returned['receipt']==sha(last/'worker-retire/dispose.json')
 fresh=cfg_new(last)
 previous=verified=restored=pair_proof=None
"""
_A43_AFTER_B51 = """ assert ref=='b51' and name=='a43'
"""


def adapt(text, leg, *, builder_sha, origin_sha, continuation=False, after_b50=False):
    """Replace only prepare after session.adapt(..., retire=...) for the given leg.

    builder_sha pins the new build81.py. origin_sha pins clear247/state.json
    or the verified retirement of B49 (PAIR261) or B50 (PAIR266).
    No file access, release generation, slot reservation or issuance here.
    """
    if (type(continuation) is not bool or type(after_b50) is not bool or (continuation and after_b50)
            or type(text) is not str or type(leg) is not str or leg not in ("A", "B")
            or any(type(v) is not str or not re.fullmatch("[0-9a-f]{64}", v)
                   for v in (builder_sha, origin_sha))):
        raise ValueError("invalid preparation arguments")
    budget = session._edits(pair249.schedule(leg))[0][1]
    pins = re.findall(r"^ assert sha\(v81/'local_retire81.py'\)=='([a-f0-9]{64})'$", text, re.M)
    if (text.count(budget) != 1 or len(pins) != 2 or pins[0] != pins[1]
            or pins[0] == session.RETIRE_SHA256):
        raise ValueError("expected the adapted schedule and retirement checks for this leg")
    node, = (n for n in ast.parse(text).body if isinstance(n, ast.FunctionDef) and n.name == "prepare")
    old = ast.get_source_segment(text, node)
    if node.decorator_list or sha256(old.encode()).hexdigest() != _PREPARE:
        raise ValueError("unrecognized W32 prepare")
    start = old.index(" last=new_open()")
    end = old.index(" assert ctl['bound']")
    prefix = f""" if not __debug__ or leg!={leg!r}:raise ValueError('wrong preparation mode or leg')
 last=new_open()
 origin259={origin_sha!r}
"""
    load = f""" builder=v81/'build81.py'
 assert sha(builder)=={builder_sha!r}
 ns=runpy.run_path(str(builder))
 origin=ns['ORIGIN259']
"""
    build = """ ids=physical_uuids(origin)
 generation=secrets.token_hex(16)
 cfg,files,ctl=ns['prepare259'](leg,generation,ids,previous,verified,restored,last,recovered81)
 assert cfg['physical_uuids']==ids and cfg['generation252']==generation
 if leg=='B':
  gpu=get(p/'resume1-read.json')['data']['uuid']
  assert gpu==get(p/'runtime.json')['data']['uuid'] and re.fullmatch('GPU-[0-9a-fA-F-]{36}',gpu)
  assert cfg['uuid']==ids[0]==gpu and cfg['worker_generation']==generation
 out=p/name
"""
    proof, match = (_B, _MATCH) if leg == "B" else (_A, "")
    if continuation or after_b50:
        # B49 never closed admission. B50 ran inside a window and has a nonempty
        # worker archive. Both use W32's recovery floor and retirement sample.
        if leg == "B":
            proof, match = (_B51 if after_b50 else _B50), " assert origin==fresh\n"
        else:
            proof = (_A43_AFTER_B51 if after_b50 else _A43) + _A
        new_generation = " generation=secrets.token_hex(16)\n"
        prior = ("b49", "b50") if after_b50 else ("b49",)
        distinct = "".join(f" assert generation!=get(p/'{name}/binding.json')['generation']\n"
                           for name in prior)
        build = session._once(build, new_generation, new_generation + distinct +
                              " assert previous is None or generation!=previous['generation252']\n")
    code = old[:start] + prefix + proof + load + match + build + old[end:]
    # Reuse the pre-build evidence. Keep client bytes, CHECKS26 and identity
    # comparisons, then write the same linked preparation-only inventory.
    code = session._once(code, """ pair_proof=None
 if ref is not None:
  assert p/ref==last
  aa=_pair_reference(ref,leg)
  pair_proof=sha(last/'success-evidence.json')
""", " if ref is not None:\n")
    code = session._once(code, "  a=load_release(last)[2].cfg", "  a=previous")
    code = session._once(code, _OLD_ORIGIN, "config_origin=config_origin")
    out = session._once(text, old, code)
    compile(out, "<prepare259>", "exec", dont_inherit=True)
    return out
