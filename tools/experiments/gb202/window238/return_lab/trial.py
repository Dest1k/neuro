"""Rehearse independent return with the guest's own isolated files and a transient unit."""
from pathlib import Path
import ast
import json
import os
import re
import signal
import socket
import stat
import subprocess as sp
import sys
import time

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from alarm import NS, GAP, WindowPlan, now, boot, require, read_alarm, send, recv, peer, asdict
from relay import replace, record, digest, encode, verify
LOCAL = os.geteuid() != 0
SYSTEM = ['--user'] if LOCAL else []
PY = '/usr/bin/python3'


def view(unit):
    result = sp.run(['systemctl', *SYSTEM, 'show', unit,
                     '-p','MainPID,InvocationID,ActiveState,ExecStopPost,SubState'],
                     text=True, capture_output=True, timeout=2)
    return dict(x.split('=',1) for x in result.stdout.splitlines() if '=' in x)


def wait(condition, seconds=4):
    end = now() + seconds*NS
    while not condition():
        require(now() < end)
        time.sleep(.005)


def start(folder, unit):
    cmd = ['systemd-run', *SYSTEM, '--quiet', '--collect', '--service-type=exec', '--unit='+unit]
    exe = [PY,'-IB',str(HERE/'relay.py'),folder.name]
    props = ['UMask=0077', 'NoNewPrivileges=yes', 'TimeoutStopSec=5s',
             'ExecStopPost='+' '.join(exe+['fallback'])]
    if not LOCAL:
        props.extend(['ProtectSystem=strict','ReadWritePaths='+str(folder),
                      'PrivateNetwork=yes','PrivateDevices=yes','ProtectHome=yes',
                      'CapabilityBoundingSet=', 'RestrictAddressFamilies=AF_UNIX'])
    for prop in props:
        cmd.extend(['--property',prop])
    sp.run(cmd+exe+['guard'], capture_output=True, check=True, timeout=4)
    wait((folder/'guard.sock').exists)
    a = view(unit)
    require(a['ActiveState']=='active' and a['SubState']=='running')
    require('fallback' in a['ExecStopPost'] and str(HERE/'relay.py') in a['ExecStopPost'])
    require(int(a['MainPID']) not in (0, os.getpid()) and len(a['InvocationID'])==32)
    return a


def proof(e, identity, plan):
    pid = int(identity['MainPID'])
    require(e['boot']==boot() and e['pid']==pid and e['unit']==identity['InvocationID'])
    require(e['plan']==asdict(plan))
    due = plan.deadline_ns - plan.reserve_ns
    require(e['due']==due)
    stamp = read_alarm(pid, e['fd'], due)
    require(0 <= stamp-e['read'] < GAP)
    return dict(operation=plan.operation, generation=plan.generation, requested_due_ns=due,
                timer_due_ns=due, confirmed_ns=stamp, independent=True)


def gate(folder):
    # Evaluate only the admission definitions in the staged candidate.
    names = {'Admission','_notice_response','_notice_text','_maintenance_interval','_admission_decision'}
    nodes = [x for x in ast.parse((HERE/'proxy.next').read_bytes()).body
             if isinstance(x,(ast.FunctionDef,ast.ClassDef)) and x.name in names]
    require(len(nodes)==len(names))
    ns = dict(time=time, os=os, stat=stat, json=json, re=re, DEFAULT_NOTICE='default',
              MAINTENANCE_FILE=folder/'marker', NOTICE_FILE=folder/'notice',
              BOOT_ID_FILE=Path('/proc/sys/kernel/random/boot_id'))
    exec(compile(ast.Module(nodes,[]),'<isolated admission>','exec'),ns)
    return ns['Admission'](),ns['_admission_decision']


def publish(folder, plan, rev):
    replace(folder/'notice', encode(plan)+b"Scheduled maintenance\n")
    record(folder/'coverage', operation=plan.operation, generation=plan.generation,
           end=plan.deadline_ns, lease=plan.lease_end_ns, revision=rev,
           isolation=plan.deadline_ns)
    replace(folder/'marker', encode(plan))
    verify(folder, plan, rev)


def case(mode):
    folder = HERE/('lab-'+mode)
    unit = 'sol-scope238-'+HERE.name+'-'+mode+'.service'
    require(re.fullmatch('[a-z0-9-]+[.]service',unit))
    folder.mkdir(mode=0o700)
    require(not view(unit).get('MainPID','0').strip('0'))
    limit = now() + 1210*NS
    record(folder/'identity', boot=boot(), operation=folder.name, owner=os.getpid(), limit=limit,
           base=digest(HERE/'proxy.C'), candidate=digest(HERE/'proxy.next'))
    replace(folder/'gateway.py',(HERE/'proxy.C').read_bytes())
    if not LOCAL:
        ledger,decision = gate(folder)
        first = ledger.snapshot(None, 0)
    identity = start(folder,unit)
    with socket.socket(socket.AF_UNIX,socket.SOCK_SEQPACKET) as s:
        s.settimeout(1)
        s.connect(str(folder/'guard.sock'))
        require(peer(s)[0] == int(identity['MainPID']))
        start_ns = now() + 90_000_000
        def plan(duration, reserve, drain):
            deadline = start_ns+duration
            return WindowPlan(operation=folder.name, generation=1, start_ns=start_ns,
                              deadline_ns=deadline, lease_end_ns=deadline,
                              reserve_ns=reserve, drain_ns=drain)
        old = plan(2*NS,1_800_000_000,80_000_000) if mode=='expire' else plan(600*NS,100*NS,55*NS)
        new = plan(1200*NS,180*NS,110*NS)
        send(s, dict(boot=boot(),plan=asdict(old)))
        initial = recv(s)
        armed = old.arm(**proof(initial,identity,old))
        require(now() < start_ns)
        publish(folder,old,0)
        wait(lambda:now()>=start_ns,1)
        def witness(p, delta):
            if LOCAL:
                return
            t0 = now()
            interval, msg = decision()
            t1 = now()
            require(interval==p.lease and msg.startswith(b'HTTP/1.1 503 '))
            n = int(re.search(rb'Retry-After: (\d+)',msg)[1])
            require((p.deadline_ns-t1+NS-1)//NS <= n <= (p.deadline_ns-t0+NS-1)//NS)
            obs = ledger.snapshot(interval, 0)
            require(obs['revision']==first['revision']+delta)
            require(all(obs[k]==first[k] for k in ('admitted','completed','active','unknown','refused')))
        witness(old,1)
        replace(folder/'gateway.py',(HERE/'proxy.next').read_bytes())
        require(digest(folder/'gateway.py')==digest(HERE/'proxy.next'))
        both = False
        if mode in ('extend','unknown','lostack','lossnew','mismatch'):
            send(s, dict(cmd='prepare',phase='draining',plan=asdict(new)))
            armed2 = recv(s)
            proof(armed2['old'],identity,old)
            proposal = proof(armed2['new'],identity,new)
            extended = armed.extend(new,**proposal)
            require(extended.previous is armed and extended.timer_due_ns > armed.timer_due_ns)
            both = True
            if mode != 'lossnew':
                publish(folder,new,1)
                witness(new,2)
                if mode != 'unknown':
                    if mode=='mismatch':
                        record(folder/'coverage', revision=0)
                    send(s,dict(cmd='commit',revision=1,phase='draining',verified=now()))
                    if mode!='mismatch':
                        review = recv(s)
                        proof(review['retained'],identity,old)
                        proof(review['pending'],identity,new)
                        if mode=='extend':
                            send(s,dict(cmd='confirm',revision=1,due=extended.timer_due_ns))
                            proof(recv(s),identity,new)
                            send(s,dict(cmd='return'))
                    else:
                        wait((folder/'returned').exists)
        elif mode=='crash':
            # Exercise the unit's own ExecStopPost only for this isolated guard.
            require(view(unit)['InvocationID']==identity['InvocationID'])
            sp.run(['systemctl',*SYSTEM,'kill','--kill-whom=main','--signal=SIGKILL',unit],
                   check=True,capture_output=True,timeout=2)
        elif mode=='finish':
            send(s,dict(cmd='return'))
        elif mode in ('expire','silence'):
            wait((folder/'returned').exists)
        else:
            require(mode=='disconnect')
    wait((folder/'post').exists)
    wait(lambda:view(unit).get('ActiveState','inactive')=='inactive')
    r = json.loads((folder/'returned').read_bytes())
    require(r['boot']==boot() and r['operation']==folder.name)
    require(r['restored']==digest(folder/'gateway.py')==digest(HERE/'proxy.C') and r['changed'])
    require(r['started']<=r['ready']<=r['opened']<old.deadline_ns)
    require(not any((folder/f).exists() for f in ('marker','notice','coverage')))
    require(r['reason']=={'extend':'return','finish':'return','expire':'alarm','crash':'post',
            'mismatch':'invalid','silence':'silence'}.get(mode,'loss'))
    if mode=='extend':
        require(r['revision']==1 and r['due']==extended.timer_due_ns)
    elif mode!='crash':
        require(r['revision']==0 and r['due']==armed.timer_due_ns)
    if mode=='expire':
        require(armed.timer_due_ns<=r['started']<old.deadline_ns)
    else:
        require(r['started']<armed.timer_due_ns)
    return dict(mode=mode, cause=r['reason'], revision=r['revision'], prior=armed.timer_due_ns,
                prepared=both, due=r['due'], start=start_ns, read=armed.confirmed_ns,
                recovery=r['started'], ready=r['ready'], opened=r['opened'],
                identity=identity['InvocationID'], admission=not LOCAL, post=True, inactive=True)


if __name__=='__main__':
    os.umask(0o077)
    for mode in sys.argv[1:]:
        require(mode in ('finish','extend','lossnew','lostack','unknown','mismatch',
                         'disconnect','silence','expire','crash'))
        record(HERE/(mode+'.result'), **case(mode))
