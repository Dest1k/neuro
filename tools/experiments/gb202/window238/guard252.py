# SPDX-License-Identifier: MIT
"""Compile a second, post-release recovery branch into the pinned pair texts.

The caller supplies RETURN249 sources, binds the fresh generation and updates
post.py and the inventory. No guest code is loaded or run by this adapter.
"""
from hashlib import sha256
from textwrap import dedent, indent

_JOBS = {
    "A": "25d7ed260776f871a787b88d20c7d3924672ac4dfc0d29cf763c3ee3bebd6eb7",
    "B": "5a2e12d7a56e9dbcd7adb49a6b928dd505394b777a7ca28a95d1ebce7edfc485",
}
_GUARD = "e2a048cd5201cfec4c5846b1ce9140b67364f57a3ba4e9ed9bd0351953f04d3f"
_ALARM = "425741592a60b913d5bb73bd5cdb5cdf2e064bdf60acf28e385f487636e0544d"
_BUDGET = "e9ca534067bf314ebc96aa4dc853b9c6c0e1cd1ff5562bfdef81c0658e7e6e3a"


def _support(guard, alarm, budget):
    for raw, pin in ((guard, _GUARD), (alarm, _ALARM), (budget, _BUDGET)):
        if type(raw) is not bytes or sha256(raw).hexdigest() != pin:
            raise ValueError("unexpected RETURN249 source")
    # Keep only the independent timer, fixed-plan checks and observer. No
    # archive defaults, service fixture, IPC supervisor or ambient imports.
    a = alarm.decode()
    b = budget.decode()
    g = guard.decode()
    body = ("from dataclasses import dataclass\nfrom pathlib import Path\n"
            "import ctypes as C, select, time, re, os\n"
            + b[b.index("def _positive("):]
            + "\n" + a[a.index("NS = "):a.index("def valid(")]
            + "\n" + g[g.index("def due_ns("):]
            + "\nreturn WindowPlan,due_ns,monitor,before_marker,after_release\n")
    return ("\ndef support252():\n" + indent(body, "    ") +
            "Plan252,due252,monitor252,before252,after252=support252()\n")


_BRANCH = r'''
guard_unit252=watch+'-guard'

def identity252():
    assert sha(base/'origin.json')==ORIGIN_PIN and boot()==expected['boot']
    origin=readrec('origin')
    assert origin['spec']['job.py']==sha(base/'job.py')
    gen=expected['generation252']
    assert re.fullmatch('[a-f0-9]{32}',gen) and origin['event'].endswith('-'+gen[:12])
    ready=readrec('verifier-ready')
    assert type(ready['pid']) is int and ready['pid']>1
    assert re.fullmatch('[a-f0-9]{32}',ready['invocation'])
    return dict(origin=ORIGIN_PIN,boot=expected['boot'],operation=origin['event'],
                generation=gen,verifier_invocation=ready['invocation'])

def units252():
    names=(guard_unit252+'.service',verifier+'.service')
    blocks=ctl('show',*names,'-p','Id','-p','MainPID','-p','InvocationID',
               '-p','ActiveState','-p','SubState','-p','ExecStopPost',timeout=2)
    found={}
    for block in blocks.split('\n\n'):
        u=dict(line.split('=',1) for line in block.splitlines())
        unit=u['Id']
        assert unit in names and unit not in found
        assert u['ActiveState']=='active' and u['SubState']=='running'
        assert int(u['MainPID'])>1 and re.fullmatch('[a-f0-9]{32}',u['InvocationID'])
        if unit==names[0]:
            assert all(x in u['ExecStopPost'] for x in ('guardpost252',ORIGIN_PIN,sha(base/'job.py')))
        found[unit]=int(u['MainPID']),u['InvocationID']
    return tuple(found[k] for k in names)

def guard_due252():
    return due252(epoch58(),ALARM58,MARK58,readrec('launch-bound')['issue_end252'])

def launch_guard252():
    identity252()
    guard_due252()
    command=[*ticket(),'guardpost252']
    assert all(v and v.isascii() and v.isprintable() and not set('%$') & set(v) for v in command)
    cmd('systemd-run','--quiet','--collect','--unit='+guard_unit252,
        '--property=Type=exec','--property=UMask=0077','--property=KillMode=control-group',
        '--property=StandardOutput=null','--property=StandardError=null',
        '--property=RuntimeMaxSec='+str(VERIFY58)+'s','--property=KillSignal=SIGKILL',
        '--property=TimeoutStopSec='+str(RESCUE58)+'s',
        '--property=ExecStopPost='+' '.join(json.dumps(v) for v in command),*ticket(),'guard252')
    wait_record58('guard-ready',EARLY58['ready'])

def guard_check252():
    proof=readrec('guard-ready')
    ident=identity252()
    due=guard_due252()
    assert proof['verifier']==readrec('verifier-ready')['pid']
    checked=before252(proof,ident,due,units252)
    return ident,due,checked

def cover252(checked_guard,lease):
    ident,due,checked=checked_guard
    cut,end=lease
    issue_end=readrec('launch-bound')['issue_end252']
    assert due==epoch58()+ALARM58*NS and checked<cut and end==cut+MARK58*NS<=issue_end
    plan=Plan252(operation=ident['operation'],generation=ident['generation'],
                 start_ns=cut,deadline_ns=end,lease_end_ns=end,
                 drain_ns=EARLY58['drain']*NS,reserve_ns=(MARK58-ALARM58)*NS)
    plan.arm(operation=ident['operation'],generation=ident['generation'],
             requested_due_ns=due,timer_due_ns=due,confirmed_ns=checked,independent=True)
    rec('guard-checked',origin=ORIGIN_PIN,due=due,checked=checked,issue_end=issue_end,cut=cut,end=end)
    assert 0<bt()-checked<50_000_000
    eligible55()

def lost252():
    # Uncertainty, a running verifier and a reported failure are distinct.
    if have('restored') or have('verify-failed') or not have('guard-ready'):
        return False
    pid=readrec('guard-ready')['verifier']
    assert type(pid) is int and pid>1 and pid==readrec('verifier-ready')['pid']
    try:
        fd=os.pidfd_open(pid)
    except ProcessLookupError:
        return not (have('restored') or have('verify-failed'))
    os.close(fd)
    return False

def observe252():
    # An unhold receipt alone is not a stock observation. Repeat the same
    # read-only status, demand, GPU and gateway checks used by the verifier.
    load53()
    assert clean()
    if have('access'):
        access=readrec('access')
        sample,h=access['sample'],access['http']
    else:
        # A killed verifier might never have registered its access check.
        # This is an independent health read, not a second model request.
        rec('guard-access-intent')
        sample=snapshot252('stock')
        assert sample[0]['interval'] is None
        h=health()
    assert h==[200,200,401]
    last,row=stock252(sample,h)
    return dict(row,sample=last,runtime=expected['runtime'])

def recover252(cause):
    effect=None
    lost=False
    valid=False
    def verify():
        proof=readrec('guard-ready')
        assert proof['identity']==identity252()
        assert proof['invocation']==os.environ['INVOCATION_ID']
        assert proof['verifier']==readrec('verifier-ready')['pid']
    def observe():
        nonlocal effect
        effect=observe252()
        return effect is not None
    try:
        verify()
        valid=True
        if cause=='post' and have('guard-result'):
            # ExecStopPost is sequential. Reuse a completed observation and
            # never retry an uncertain release. Otherwise take over below.
            result=readrec('guard-result')
            assert result['origin']==ORIGIN_PIN
            outcome,effect=result['outcome'],result['effect']
        elif cause=='post' and not (have('restored') or have('verify-failed') or lost252()):
            # Only the observer died. Preserve the active verifier's turn.
            outcome='original-rescue'
        else:
            outcome=after252(globals(),verify,observe)
    except Exception:
        outcome,effect='reconcile',None
    if valid:
        try:
            lost=lost252()
        except OSError:
            pass
    rec('guard-post' if cause=='post' else 'guard-result',cause=cause,
        origin=ORIGIN_PIN,outcome=outcome,effect=effect,verifier_lost=lost)

def run_guard252():
    def publish(**proof):
        rec('guard-ready',**proof)
    monitor252(identity252(),guard_due252(),readrec('verifier-ready')['pid'],publish,recover252)
'''


def adapt(job: str, leg: str, *, guard: bytes, alarm: bytes, budget: bytes) -> str:
    """Apply after pair249.configure_request and before site generation binding."""
    if type(job) is not str or sha256(job.encode()).hexdigest() != _JOBS.get(leg):
        raise ValueError("expected the prepared pair249 job")
    support = _support(guard, alarm, budget)

    def change(old, new):
        nonlocal job
        if job.count(old) != 1:
            raise ValueError("missing or ambiguous guard anchor")
        job = job.replace(old, new)

    # Factor exactly the same stock verification from verify_return. Only
    # that original verifier is allowed to create the restored record.
    start = job.index("        from phases import recovery_observation\n")
    end = job.index("        assert clean()\n", start)
    snapshot = dedent(job[start:end]).replace(
        "from phases import recovery_observation\ndef snapshot84(stage):",
        "def snapshot252(stage):\n    from phases import recovery_observation")
    change(job[start:end], "")
    change("first_sample=snapshot84('unhold')", "first_sample=snapshot252('unhold')")
    change("        rec('access',http=h)", "        rec('access',http=h,sample=first_sample)")
    change("    from operate import b\n    public=None", """    _,row=stock252(first_sample,h)
    rec('restored',**row)

""" + snapshot +
           """
def stock252(first_sample,h):
    before=first_sample[0]
    snapshot84=snapshot252
    from operate import b
    public=None""")
    change("    rec('restored',group=", "    return last_sample,dict(group=")
    change("rec('verifier-ready')", "rec('verifier-ready',pid=os.getpid(),invocation=os.environ['INVOCATION_ID'])")
    change("verifier+'.service'):", "verifier+'.service',guard_unit252+'.service'):")
    change(" wait_record58('verifier-ready',3)\n watchdog()",
           " wait_record58('verifier-ready',3)\n launch_guard252()\n watchdog()")
    change(" assert not have('rescue-start')",
           " assert not have('rescue-start') and not have('guard-result') and not have('guard-post')")
    # Keep systemd round trips outside the strict open-to-closed sample gap.
    change("        ch=Phases.from_public(", "        checked_guard=guard_check252()\n"
           "        ch=Phases.from_public(")
    change("        lease=(cut,cut+MARK58*NS)\n",
           "        lease=(cut,cut+MARK58*NS)\n        cover252(checked_guard,lease)\n")
    change("def perform(action):", support + _BRANCH + "\ndef perform(action):")
    change("assert action in ('apply','rescue','postapply','verify')",
           "assert action in ('apply','rescue','postapply','verify','guard252','guardpost252')")
    change("    if action=='apply':\n        try:",
           "    if action=='guard252':return run_guard252()\n"
           "    if action=='guardpost252':return recover252('post')\n"
           "    if action=='apply':\n        try:")
    compile(job, "<paired-guard>", "exec", dont_inherit=True)
    return job
