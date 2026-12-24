# SPDX-License-Identifier: MIT
"""Observe the independent fallback without creating a successful trial record."""
from textwrap import indent

from tools.experiments.gb202.window238 import pair249


def _once(source, old, new):
    if source.count(old) != 1:
        raise ValueError("unexpected observation template")
    return source.replace(old, new)


# Executed only in the guest observer. The retained systemd rescue owns its
# original records. Wait for it even if the second observer has finished.
_EXIT = """if have('rescue-end'):
    if have('restored') or have('verify-failed'):
        break
    if have('guard-post') and g['readrec']('guard-post').get('verifier_lost') is True:
        break"""


# This is an outcome for reconciliation. It never satisfies the normal
# 'restored' precondition at certification or authorizes another operation.
_OUTCOME = """def fallback252(records, origin, gone, clear):
    if 'restored' in records:
        return 'verifier'
    post = records.get('guard-post', {})
    if post.get('verifier_lost') is not True:
        return 'unconfirmed'
    if (not gone or not clear or post.get('origin') != origin
            or post.get('outcome') != 'observed' or 'rescue-end' not in records
            or 'released' not in records or not isinstance(post.get('effect'), dict)):
        return 'verifier-lost-reconcile'
    state = post['effect']
    if (state.get('http') != [200, 200, 401] or state.get('stock_mode') not in
            ('idle', 'hot', 'delegated') or not isinstance(state.get('gate'), dict)
            or state['gate'].get('interval', False) is not None
            or any(type(state.get(k)) is not int or state[k] <= 0
                   for k in ('stock', 'birth', 'runtime', 'miner'))):
        return 'verifier-lost-reconcile'
    return 'verifier-lost-observed'
"""


def steps(text, leg):
    plan = pair249.schedule(leg)
    if f"limit=stamp+{plan.observe_s}*10**9" not in text:
        raise ValueError("unmatched observer budget")
    # stamp is pre['at'] sampled in the guest before submit('launch').
    # The host still reserves MARK58 + 16 s at submit. The guest checks
    # ready -> launch < 6 s, launch -> cut < 10 s and the full remaining lease.
    text = _once(text, "**({'open_direct':opened} if step=='ready' else {})",
                 "**({'open_direct':opened} if step=='ready' else "
                 "{'issue_end252':stamp+(g['MARK58']+16)*10**9})")
    text = _once(text, "g['verifier']+'.service')",
                 "g['verifier']+'.service',g['guard_unit252']+'.service')")
    text = _once(text, "                if have('rescue-end') and "
                 "(have('restored') or have('verify-failed')):break", indent(_EXIT, ' '*16))
    text = _once(text, "        print(json.dumps(dict(gone=gone,clear=g['clean'](),records=records,",
                 indent(_OUTCOME, ' '*8) + "        clear252=g['clean']()\n"
                 "        recovery252=fallback252(records,g['ORIGIN_PIN'],gone,clear252)\n"
                 "        print(json.dumps(dict(gone=gone,clear=clear252,recovery252=recovery252,records=records,")
    compile(text, "steps.inc", "exec", dont_inherit=True)
    return text


def controller(text, leg):
    plan = pair249.schedule(leg)
    if f"<{plan.total_s}*NS" not in text:
        raise ValueError("unmatched controller budget")
    anchor = "    timing84=rows['success']"
    proof = f"""    extra252=rows['guard-checked']
    ready252=rows['guard-ready']
    origin252=out['audit']['origin.json']
    assert extra252['origin']==origin252==ready252['identity']['origin']
    assert ready252['identity']['generation']==cfg['generation252']
    assert ready252['identity']['boot']==cfg['boot']
    assert extra252['due']==ready252['due']==rows['budget']['t'][1]+{plan.alarm_s}*NS
    assert ready252['confirmed']<=extra252['checked']<extra252['cut']<extra252['due']
    assert extra252['end']==extra252['cut']+{plan.total_s}*NS
    assert extra252['end']<=extra252['issue_end']==rows['launch-bound']['issue_end252']
    assert out['recovery252']=='verifier'
"""
    result = _once(text, anchor, proof + anchor)
    compile(result, "controller.py", "exec", dont_inherit=True)
    return result
