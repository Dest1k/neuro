"""Integrated test of BOOTTIME + Phases and Admission in a private checkout."""
from pathlib import Path
import os
import socket
import sys
import json
import time

HERE = Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
from trial import LOCAL, start, view, gate, publish, wait
from alarm import now, NS, boot, require, WindowPlan
from relay import record, replace, digest, verify, encode
from join import Controller


def run(mode):
    require(mode in ('active','idle','late','stale','uncertain','revoked'))
    folder = HERE/('lab-'+mode)
    unit = 'sol-scope238-'+HERE.name+'-'+mode+'.service'
    folder.mkdir(mode=0o700)
    require(view(unit).get('ActiveState','inactive')=='inactive')
    ledger,decision = gate(folder)
    pending = mode=='active'
    if pending:
        request,reply = ledger.decide(decision)
        require(request and reply is None)
    generation = os.urandom(16).hex()
    limit = now()+1250*NS
    binding = dict(boot=boot(), operation=folder.name, owner=os.getpid(), limit=limit,
                   base=digest(HERE/'proxy.C'), candidate=digest(HERE/'proxy.next'))
    record(folder/'identity', **binding)
    replace(folder/'gateway.py',(HERE/'proxy.C').read_bytes())
    identity = start(folder,unit)
    with socket.socket(socket.AF_UNIX,socket.SOCK_SEQPACKET) as s:
        s.settimeout(.3)
        s.connect(str(folder/'guard.sock'))
        cut = now()+30_000_000
        def plan(duration, reserve):
            end = cut+duration*NS
            return WindowPlan(operation=folder.name,generation=generation,start_ns=cut,
                              deadline_ns=end,lease_end_ns=end,drain_ns=55*NS,reserve_ns=reserve*NS)
        old,new = plan(600,100),plan(1200,180)
        def check(p):
            require(json.loads((folder/'identity').read_bytes())==binding)
            require(p in (old,new) and p.deadline_ns<=limit)
            require(boot()==binding['boot'] and not (folder/'STOP').exists())
            require(not (folder/'returned').exists())
        def update(p,r):
            publish(folder,p,r)
            if mode=='stale':
                ledger.revision += 1
            if mode=='uncertain':
                raise TimeoutError("no response after lease write")
            if mode=='revoked':
                record(folder/'STOP', value=True)
        def read(pid,gen):
            t0 = now()
            require(pid==os.getpid() and gen==generation)
            if LOCAL:
                # Local UID is not the guest root. Use a private marker fixture.
                interval = None
                if (folder/'marker').exists():
                    raw = (folder/'marker').read_bytes()
                    p, = [p for p in (old,new) if raw==encode(p)]
                    if p.start_ns <= now() < p.lease_end_ns:
                        interval = p.lease
            else:
                interval, response = decision()
                if interval:
                    require(response.startswith(b'HTTP/1.1 503 '))
            row = ledger.snapshot(interval,0)
            if interval:
                row['interval'] = list(interval)
            row.update(pid=pid,generation=gen,at=now())
            return row,t0,now()
        ctl = Controller(s,identity,check,update,limit)
        original = ctl.arm(old,os.getpid(),generation,read)
        require(original.confirmed_ns<now()<cut)
        publish(folder,old,0)
        while now()<cut:
            time.sleep(.0005)
        first = ctl.trace.step(lease=old.lease)
        require(first==('draining' if pending else 'idle'))
        replace(folder/'gateway.py',(HERE/'proxy.next').read_bytes())
        ctl.heartbeat()
        previous = ctl.trace.last
        try:
            if mode=='late':
                # Stale gateway witness cannot authorize an extension.
                time.sleep(.055)
            new_alarm = ctl.extend(new)
        except (ValueError,TimeoutError):
            require(mode in ('stale','uncertain','late','revoked') and not ctl.alive)
        else:
            require(mode in ('idle','active') and new_alarm.previous is original)
            require(len(ctl.trace.extensions)==1 and ctl.trace.last['revision']==previous['revision']+1)
            require(ctl.trace.last['admitted']==previous['admitted'])
            if pending:
                require(ctl.trace.phase=='draining' and request in ledger.live)
                ledger.finish(request, True)
                require(ctl.trace.step()=='idle' and ctl.trace.last['completed']==1)
            ctl.heartbeat()
            ctl.finish()
        wait((folder/'post').exists)
        wait(lambda:view(unit).get('ActiveState','inactive')=='inactive')
        result = json.loads((folder/'returned').read_bytes())
        require(result['changed'] and result['restored']==binding['base'])
        require(result['ready']<=result['opened']<original.timer_due_ns)
        require(not (folder/'marker').exists() and digest(folder/'gateway.py')==binding['base'])
        require(result['revision']==int(mode in ('active','idle')))
        require(result['due']==cut+(1020 if result['revision'] else 500)*NS)
        require(result['reason']==('return' if result['revision'] else 'loss'))
        return dict(mode=mode, guest_marker=not LOCAL, phase=first, applied=result['revision'],
                    before=previous['revision'], seen=ctl.trace.last['revision'],
                    gap_ns=ctl.trace.max_gap_ns, completed=ledger.completed,
                    cause=result['reason'], due_ns=result['due']-cut, opened=result['opened'],
                    ready=result['ready'], activation=identity['InvocationID'],inactive=True)


if __name__=='__main__':
    os.umask(0o077)
    for mode in sys.argv[1:]:
        record(HERE/(mode+'.result'), **run(mode))
