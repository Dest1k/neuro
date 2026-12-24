# SPDX-License-Identifier: MIT
"""Reconcile one observed stock thaw in an in-memory copy of the G02 job."""

from hashlib import sha256

SOURCE_SHA256 = "9d2858b8b1b85388a27b8e196eaa6012c38e15b4c9858d625350651bad608035"


_CHECKS = '''
def frozen241(s):
    # Only an idle, armed freeze of this exact workload is a thaw witness.
    if (s['srb_state']!='paused' or s['active'] or s['queued']
            or not s['miner_paused'] or s.get('idle_remaining') is None):
        return None
    status19(s)
    triple=status64(s,'paused')
    group={'settling':True}
    assert group64(group)==expected['group_end']
    if group['final']==1:
        return triple

def generation241(start):
    baseline=(start['runtime'],start['miner'])
    if not have('group-release'):
        assert not have('halt') and not have('committed')
        return baseline
    record=readrec('group-release')
    target=record['expected_generation']
    assert type(target) is list and len(target)==3 and all(type(v) is int and v>=0 for v in target)
    assert target[0]==baseline[0]
    if target[1]!=baseline[1]:
        assert target[1]==baseline[1]+1
        prior=record['frozen']
        assert prior==[*baseline,target[2]] and all(type(v) is int for v in prior)
    # Both sides of the final isolation step observed the very same triple.
    stamp=readrec('cut')['t'][1]
    for key in ('idle-boundary','idle-before'):
        item=readrec(key)
        detail=item['detail']
        assert stamp<=item['t'][1]<=record['t'][1]
        assert detail['observed']==target+[0]
        assert detail['identity']==detail['last']['identity']==expected['group_end']
        assert detail['final']==detail['last']['final']==0
        stamp=item['t'][1]
    return tuple(target[:2])

def before_halt241(first):
    start=readrec('startup')
    assert stock19()==(start['stock'],start['birth'])
    live=ac.status()
    assert status64(live,'running')==first==readrec('group-release')['expected_generation']
    assert status19(live)[:2]==generation241(start)

def ready_stock241(start,recovering):
    # Never hold a healthy rollback closed solely on a historical miner
    # counter. Audit still checks the exact release after reopening.
    live=status19(ac.status())
    assert live[0]==start['runtime'] and live[2:]==(False,0,0)
    if not recovering:
        assert have('halt') and live[:2]==generation241(start)
    clear26(demand())
    assert status19(ac.status())==live
'''


def adapt(job: str) -> str:
    """Run on the unmodified G02 job before any other edits or digest updates."""
    if type(job) is not str or sha256(job.encode()).hexdigest() != SOURCE_SHA256:
        raise ValueError("unrecognized G02 job")
    for old, new in (
        ("def ready241(changed):", _CHECKS + "\ndef ready241(changed, *, recovering=False):"),
        ("    assert status19(ac.status())==(start['runtime'],start['miner'],False,0,0)\n"
         "    clear26(demand())", "    ready_stock241(start,recovering)"),
        ("    ready241(changed)\n", "    ready241(changed,recovering=True)\n"),
        (" st19=status19(ac.status())", " initial241=ac.status()\n st19=status19(initial241)"),
        ("miner=st19[1],admitted=", "miner=st19[1],frozen=frozen241(initial241),admitted="),
        ("    observations=0\n    while True:", "    observations=0\n"
         "    frozen=readrec('startup')['frozen']\n    while True:"),
        ("        observations+=1", "        frozen=frozen241(a) or frozen\n        observations+=1"),
        ("observations=observations,expected_generation=current[:3]",
         "observations=observations,expected_generation=current[:3],frozen=frozen"),
        (" early58('stop')\n rec('halt',", " before_halt241(first)\n early58('stop')\n rec('halt',"),
        ("gens==(start['runtime'],start['miner'])", "gens==generation241(start)"),
        ("assert all(start[k]==sample[k] for k in ('stock','birth','runtime','miner'))",
         "assert all(start[k]==sample[k] for k in ('stock','birth'))\n"
         " assert (sample['runtime'],sample['miner'])==generation241(start)"),
    ):
        if job.count(old) != 1:
            raise ValueError("unexpected generation check")
        job = job.replace(old, new, 1)
    compile(job, "<generation241>", "exec", dont_inherit=True, optimize=0)
    return job
