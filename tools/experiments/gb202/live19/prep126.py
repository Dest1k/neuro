# SPDX-License-Identifier: MIT
"""Offline edits for the preparation and reference selection of WIDE118.

The last closed operation supplies the current state, even when it did
not produce a measurement. The measured job and live readers stay intact.
"""
import inspect
from textwrap import dedent


def stage_sample(read, sleep, clock):
    """Match the bounded public preparation reads before the first write."""
    start = clock()
    for attempt in range(1, 4):
        try:
            return read(), attempt
        except (OSError, ValueError) as error:
            if isinstance(error, TimeoutError) and attempt < 3:
                sleep(.20)
                continue
            # Keep diagnostics, never exception strings or a partial response.
            return None, dict(staged=False, read_error=type(error).__name__,
                              attempts=attempt, elapsed_ns=clock()-start)


def measurement_source(last, source, leg, get, sha):
    """Accept an adjacent measured leg across one proven non-window only.

    The caller has already checked the latest closure, operator ledger,
    prior measured leg, returned state and absence of an active operation.
    """
    if last == source:
        return source
    closed = get(last/'closed.json')
    proof = get(last/'no-window.json')
    issued = get(last/'issued.json')
    binding = get(last/'binding.json')
    prior = source/('worker-closed.json' if leg == 'A' else 'closed.json')
    if not (closed['proof'] == sha(last/'no-window.json')
            and closed['previous'] == sha(last/'issued.json')
            and issued['binding'] == sha(last/'binding.json')
            and issued['previous'] == sha(prior)
            and closed['operation'] == issued['operation'] == binding['operation'] == proof['operation']
            and closed['leg'] == proof['leg'] == binding['leg'] == leg
            and binding['pair_ref'] == proof['prior_window'] == source.name
            and binding['pair_proof'] == sha(source/'success-evidence.json')):
        raise ValueError('not the adjacent measured leg')
    for record in (proof, closed):
        if not (record['no_window'] is True and record['no_hold'] is True
                and record['delivery_unknown'] is False and record['hardware_trial'] is False
                and record['delivery'] == record['model_requests'] == 0):
            raise ValueError('intervening activity or unknown delivery')
    if proof['return_ok'] is not True or proof['success'] is not False:
        raise ValueError('unverified non-window')
    return source


def _swap(src, old, new):
    if src.count(old) != 1:
        raise ValueError('unexpected template for ' + old[:32])
    return src.replace(old, new)


def transform(files):
    """Adapt only the pre-directory snapshot and its receipt reader."""
    out = dict(files)
    stage = out['release/stage.inc'].decode()
    call = "r,lo,hi=read3(expect['PROXY'],expect['APPGEN'])"
    read = inspect.getsource(stage_sample) + dedent("""
        _snapshot,_attempts=stage_sample(
            lambda: read3(expect['PROXY'],expect['APPGEN']),_time3.sleep,_g3clock)
        if _snapshot is None:
            print(json.dumps(_attempts,allow_nan=False),flush=True)
            raise SystemExit(0)
        r,lo,hi=_snapshot""")
    stage = _swap(stage, call, read)
    if stage.index('_snapshot,_attempts=') > stage.index('base.mkdir('):
        raise ValueError('snapshot after staging')
    stage = _swap(stage, 'dict(staged=True,identity=', 'dict(staged=True,attempts=_attempts,identity=')
    ctl = out['controller.py'].decode()
    key = "    accepted=stage['staged']"
    ctl = _swap(ctl, key, key + """
    if not accepted and 'read_error' in stage:
        raise RuntimeError('preparation sample unavailable, see stage receipt')
    if accepted:
        stage=stage.copy()
        attempts=stage.pop('attempts',None)
        if type(attempts) is not int or not 1<=attempts<=3:
            raise RuntimeError('invalid preparation sample count')""")
    out['release/stage.inc'] = stage.encode()
    out['controller.py'] = ctl.encode()
    return out


def session(src):
    """Keep new_open, cfg_new, prior ledger and configuration origin on last."""
    key = 'def _pair_link(folder,bind,last):'
    src = _swap(src, key, inspect.getsource(measurement_source) + '\n' + key)
    src = _swap(src, """ assert last==p/ref
 first=_pair_reference(ref,bind['leg'])
 assert bind['pair_proof']==sha(last/'success-evidence.json')""",
                """ first=_pair_reference(ref,bind['leg'])
 measured=measurement_source(last,p/ref,bind['leg'],get,sha)
 assert bind['pair_proof']==sha(measured/'success-evidence.json')""")
    src = _swap(src, """  assert p/ref==last
  aa=_pair_reference(ref,leg)""", """  aa=_pair_reference(ref,leg)
  measured=measurement_source(last,p/ref,leg,get,sha)""")
    for old in ("pair_proof=sha(last/'success-evidence.json')",
                "(last/'release/client.py').read_bytes()",
                "(last/'release/job.py').read_bytes()",
                "a=load_release(last)[2].cfg"):
        src = _swap(src, old, old.replace('last', 'measured'))
    return src
