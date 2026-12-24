# SPDX-License-Identifier: MIT
"""Synchronize observation with the report, without lengthening any restriction."""

REPORT = 265
ARM = 5
OBSERVE = ARM + REPORT + 5
QUIET = 4
TRANSPORT = OBSERVE + QUIET + 12
AUDIT, CLEAN = 38, 52
FINAL = TRANSPORT + AUDIT + CLEAN + 24
FINISH = FINAL + 16

# A failure before the verifier was even ready has no independent result.
# Only this path may use two ordinary fresh audit readings in its place.
_PREDICATE = '''
def aborted_before_verifier(names):
    names=set(names)
    required={'origin','start','startup','budget','opened','released'}
    possible=required|{'watch-ready','armed','early','failure','critical','ended',
                       'rescue-start','rescue-end','cleanup-pending'}
    return (required<=names<=possible and
            ('rescue-start' in names)==('rescue-end' in names) and
            ('watch-ready' not in names or 'rescue-end' in names))
'''


def adapt(files, once):
    new = files.copy()
    job = new['release/job.py']
    job = once(job, 'FINAL58=108,160,265,280', f'FINAL58=108,160,{REPORT},{FINAL}')
    job = once(job, 'min(limit,epoch58()+265*10**9) if prior',
               'min(limit,epoch58()+(FINAL58-16)*10**9) if prior')
    new['release/job.py'] = job

    observe = once(new['release/observe.inc'],
                   "end=min(g['bt']()+251*10**9,submitted+253*10**9)",
                   f"end=submitted+{OBSERVE}*10**9")
    observe = once(observe, "        if have('ended') and not have('budget'):break",
                   """        if have('ended') and not have('budget'):break
        if have('released') and not have('verifier-ready'):break""")
    # Service disappearance is still checked below, including during early abort.
    observe = once(observe, "limit=min(end,g['bt']()+4*10**9)",
                   f"limit=min(end+{QUIET}*10**9,g['bt']()+{QUIET}*10**9)")
    new['release/observe.inc'] = observe

    ctl = _PREDICATE + new['controller.py']
    ctl = once(ctl, "submitted=submit['at']),259)", f"submitted=submit['at']),{TRANSPORT})")
    ctl = once(ctl, "        if 'budget' in seen:assert {'result','released','opened','rescue-end'}<=seen",
               """        if 'budget' in seen:
            assert aborted_before_verifier(seen) or {'result','released','opened','rescue-end'}<=seen""")
    ctl = once(ctl, "        assert {'opened','released','result','startup','rescue-end'}<=rows.keys()",
               """        if aborted_before_verifier(rows):
            assert not (out['restricted'] or out['committed'] or out['cut'] or out['returned']['restarted'])
        else:
            assert {'opened','released','result','startup','rescue-end'}<=rows.keys()""")
    new['controller.py'] = once(ctl, "<280*NS", f"<{FINAL}*NS")

    finish = _PREDICATE + new['finish/finish.py']
    finish = once(finish, '    budget = "budget" in rows',
                  '    budget = "budget" in rows\n    aborted = aborted_before_verifier(rows)')
    finish = once(finish, '        assert "startup" in rows and g["confirm58"]()',
                  '''        if aborted:
            assert not restricted and not cut and not committed
            assert rows["budget"]["t"][1] <= rows["opened"]["t"][1] <= rows["released"]["t"][1]
            assert rows["released"]["t"][1] < g["epoch58"]()+g["CLEAN58"]*10**9
        else:
            assert "startup" in rows and g["confirm58"]()''')
    finish = once(finish, '    if budget:\n        assert all(rows["result"]',
                  '    if budget and not aborted:\n        assert all(rows["result"]')
    if finish.count('g["left58"](265)') != 2:
        raise ValueError("unexpected cleanup boundary")
    finish = finish.replace('g["left58"](265)', 'g["left58"](g["FINAL58"]-16)')
    new['finish/finish.py'] = once(finish, '< 280 * 10**9', '< g["FINAL58"] * 10**9')
    return new
