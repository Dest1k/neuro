# SPDX-License-Identifier: MIT
"""Observe the systemd queue without retaining per-job names or identifiers."""

SNAPSHOT = '''
def jobs241(raw):
    if type(raw) is not str:raise ValueError('job list')
    rows=raw.strip().splitlines()
    if not rows:return {'count':0,'class':'none','state':'none'}
    if len(rows)>65535:raise ValueError('job count')
    classes,states=set(),set()
    for line in rows:
        fields=line.split()
        if len(fields)!=4:raise ValueError('job row')
        n,unit,kind,state=fields
        if not (n.isascii() and n.isdecimal() and 0<int(n)<2**32 and
                kind in ('start','stop','reload','restart','verify-active','nop','try-restart','reload-or-start','try-reload') and
                state in ('running','waiting')):raise ValueError('job fields')
        stem,_,suffix=unit.rpartition('.')
        if not stem or suffix not in ('service','scope','timer','target','socket','path','mount','automount','swap','device','slice'):
            raise ValueError('job class')
        classes.add(suffix if suffix in ('service','timer','scope') else 'other')
        states.add(state)
    def label(values):return next(iter(values)) if len(values)==1 else 'mixed'
    return {'count':len(rows),'class':label(classes),'state':label(states)}
'''

PRECHECK = SNAPSHOT + '''
import json,subprocess
print(json.dumps(jobs241(subprocess.check_output(
    ['systemctl','list-jobs','--no-legend','--plain'],stderr=subprocess.DEVNULL,text=True,timeout=3))))
'''

VALID = '''
def valid_jobs241(item):
    return (type(item) is dict and item.keys()=={'count','class','state'} and
            type(item['count']) is int and 1<=item['count']<=65535 and
            item['class'] in ('scope','service','timer','other','mixed') and
            item['state'] in ('running','waiting','mixed') and
            (item['count']>1 or 'mixed' not in (item['class'],item['state'])))
'''

_CHECK = '''
class JobBusy241(RuntimeError):pass

def check_jobs241():
    row=jobs241(text('systemctl','list-jobs','--no-legend','--plain'))
    if row['count']:
        o['jobs']=row
        raise JobBusy241()
'''

# Only an explicitly opted-in, read-only gatecheck can wait. The recursive
# check has no opt-in. Repeat the complete gate (including managed5) once
# after separately observing an empty queue, not the surrounding operation.
_WAIT = ''' try:assert managed5()
 except JobBusy241:
  if live is not False or not probe_end:raise
  eligible55()
  assert not any(have(k) for k in ('start','budget','intent','entry','cut','halt'))
  old_gate19()
  plain()
  if bt()+8*10**9>=probe_end:raise
  time.sleep(.25)
  eligible55()
  if bt()+6*10**9>=probe_end:raise TimeoutError('probe')
  check_jobs241()
  gatecheck(False)
  if bt()>=probe_end:raise TimeoutError('probe')
  return
'''


def _once(source, old, new):
    if source.count(old) != 1:
        raise ValueError("unexpected job check fragment")
    return source.replace(old, new, 1)


def adapt(job: str) -> str:
    job = _once(job, "def managed5():", SNAPSHOT + _CHECK + "\ndef managed5():")
    job = _once(job, "    assert not text('systemctl','list-jobs','--no-legend','--plain')\n",
                "    check_jobs241()\n")
    job = _once(job, "def gatecheck(live):", "def gatecheck(live, *, probe_end=0):")
    head, tail = job.split("def gatecheck(live, *, probe_end=0):")
    gate, after = tail.split("def eligible55():")
    gate = _once(gate, "\n assert managed5()\n", "\n" + _WAIT)
    job = head + "def gatecheck(live, *, probe_end=0):" + gate + "def eligible55():" + after
    compile(job, "<job-probes>", "exec")
    return job


def probes(files):
    out = files.copy()
    dry, ready = out["release/dry.inc"], out["release/ready.inc"]
    call = "g['gatecheck'](False)"
    dry = _once(dry, "_phase='before-probes'", "_probe_end=g['bt']()+25*10**9\n_phase='before-probes'")
    dry = _once(dry, call, "g['gatecheck'](False,probe_end=_probe_end)")
    dry = _once(dry, "print(json.dumps(result))",
                "if 'jobs' in g['o']:result['jobs']=g['o']['jobs']\nprint(json.dumps(result))")
    ready = _once(ready, "def sample():", "_wait_jobs=False\ndef sample():")
    ready = _once(ready, call, "g['gatecheck'](False,probe_end=(r['begin']+15*10**9 if _wait_jobs else 0))")
    ready = _once(ready, "print(json.dumps(r))",
                  "if 'jobs' in g['o']:r['jobs']=g['o']['jobs']\nprint(json.dumps(r))")
    out["release/dry.inc"], out["release/ready.inc"] = dry, ready
    out["controller.py"] = VALID + out["controller.py"]
    return out
