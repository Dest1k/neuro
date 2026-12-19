"""Replay the source-level receive decision only. No NTP client or transport."""
from pathlib import Path
import hashlib,json,os,subprocess,sys,tempfile
if not __debug__ or not sys.flags.isolated: raise SystemExit("use python3 -IBS without -O")
ROOT=Path(__file__).resolve().parent
def pinned(p,digest):
    buf=p.read_bytes()
    if hashlib.sha256(buf).hexdigest()!=digest: raise ValueError(p.name)
    return buf.decode()
def build(src,work,opt):
    code=pinned(src/'timesyncd-manager.c','a02eeedf45a2285c72b75c9f6c9f98f54bf611fdc20d73ef9045f61fc827758f')
    bus=pinned(src/'timesyncd-bus.c','1250afbdcd8c941c7571ad2025bde7ad1c790661b9e6d33fa1a1634ec7f05d8c')
    assert code.count('m->trans_time_mon')==1 and 'm->trans_time_mon' not in bus
    order=['triple_timestamp_now(&dts)', 'r = manager_adjust_clock(m,', 'r = touch(', 'm->ntpmsg = ntpmsg;', 'm->dest_time = *recv_time;', 'sd_bus_emit_properties_changed(']
    rx=code[code.index('static int manager_receive_response('):]
    assert [rx.index(p) for p in order]==sorted(rx.index(p) for p in order)
    assert 'timespec_load(&m->dest_time)' in bus and 'timespec_load(&m->origin_time)' in bus
    assert bus.count('SD_BUS_METHOD')==1 and '"SetRuntimeNTPServers"' in bus
    lines=code.splitlines(True)
    # Pinned constants, timestamp decoding, adjust, sample, poll and receive functions.
    selected=''.join(''.join(lines[i-1:j]) for i,j in [(44,62),(70,81),(239,629)])
    stub=(ROOT/'receiver_stub.c').read_text()
    unit=stub.replace('/* INSERT_PINNED_FUNCTIONS */',selected)
    exe=work/('decision'+opt)
    env={'PATH':'/usr/bin:/bin','TMPDIR':str(work),'LC_ALL':'C'}
    def run(*cmd,data=''):
        return subprocess.run(cmd,env=env,input=data,text=True,stdout=subprocess.PIPE,timeout=10,check=True).stdout
    run('cc','-std=gnu17','-Wall','-Wextra','-Werror','-fno-fast-math',opt,'-x','c','-','-o',str(exe),'-lm',data=unit)
    # No transport, clocks, files, shell, or event-loop primitives in the unit under test.
    syms={line.split()[-1].split('@')[0] for line in run('nm','-D','-u',str(exe)).splitlines() if line.strip()}
    allowed={'__assert_fail','__errno_location','__libc_start_main','__cxa_finalize','__gmon_start__',
        '__stack_chk_fail','__isoc99_scanf','__isoc23_scanf','__printf_chk','printf','strlen','puts',
        '_ITM_deregisterTMCloneTable','_ITM_registerTMCloneTable','__popcountdi2','memcpy','memset',
        'ntohl','ntohs','htons','htonl','pow','sqrt','fabs'}
    if syms-allowed: raise ValueError(sorted(syms-allowed))
    return lambda data:run(str(exe),data=data),sorted(syms)
if __name__=='__main__' and sys.argv[1:] and sys.argv[1]=='compile':
    with tempfile.TemporaryDirectory(dir=ROOT) as td:
        for opt in ('-O0','-O2'):
            _,imports=build(Path(sys.argv[2]),Path(td),opt)
            print(opt,imports)

# These are offline counterexamples, never a permission to forward a datagram.
NS=10**9
MS=10**6
EPOCH=2208988800
BASE=1797683530*NS
def wire(ns):
    return ((ns+EPOCH*NS)<<32)//NS
def ns_floor(raw):
    return (raw*NS>>32)-EPOCH*NS

def cases(observations):
    expected={}
    def add(name,trace,decision,**changes):
        trial=dict(a=BASE,x=wire(BASE+55*MS),y=wire(BASE+56*MS),d=BASE+101*MS,
                   now=BASE+102*MS,stamp=1,nonce=1,peer=1,pending=1,fail=0,count=1,delay=0,disp=0,
                   first_ack=True,second_ack=True,current_epoch=True,confirmed_at=BASE-NS,anchor=BASE-2*NS,
                   continuity=True,tx_known=True,now_known=True,age_to_effect=MS)
        trial.update(changes)
        assert name not in expected
        expected[name]=(trial,trace,decision)
    add('fresh','SMB','eligible')
    add('fresh_first','SMB','eligible',count=0)
    add('wire_expired','SMB','wire_age',x=wire(BASE+700*MS),y=wire(BASE+701*MS),d=BASE+1401*MS,now=BASE+1402*MS)
    add('wire_equal_limit','SMB','wire_age',x=wire(BASE+650*MS),y=wire(BASE+651*MS),d=BASE+1300*MS,now=BASE+1301*MS)
    add('handler_late','SMB','decision_age',now=BASE+1402*MS)
    add('decision_equal_limit','SMB','decision_age',now=BASE+1300*MS)
    add('effect_equal_limit','SMB','effect_age',now=BASE+1299*MS)
    add('no_effect_bound','SMB','unknown',age_to_effect=None)
    add('foreign_nonce','-','identity',nonce=0)
    add('foreign_peer','-','identity',peer=0)
    add('no_pending','-','identity',pending=0)
    add('missing_t4','-','unknown',stamp=0)
    add('unverified_t1','SMB','unknown',tx_known=False)
    add('unverified_now','SMB','unknown',now_known=False)
    add('clock_discontinuity','SMB','unknown',continuity=False)
    add('anchor_equal_limit','SMB','anchor',anchor=BASE+103*MS-2400*NS,confirmed_at=BASE-2399*NS)
    add('second_unconfirmed','SMB','activation',second_ack=False)
    add('first_unconfirmed','SMB','activation',first_ack=False)
    add('lost_confirmation','SMB','activation',current_epoch=False)
    add('at_confirmation','SMB','activation',confirmed_at=BASE)
    add('early_request','SMB','activation',confirmed_at=BASE+1)
    add('root_distance','-','root',delay=11*65536)
    add('wide_interval','SMB','offset',x=wire(BASE+300*MS),y=wire(BASE+301*MS),d=BASE+601*MS,now=BASE+602*MS)
    add('below_step_above_limit','SMB','offset',x=wire(BASE+350*MS),y=wire(BASE+351*MS))
    add('jump_after_warmup','JMB','offset',x=wire(BASE+650*MS),y=wire(BASE+651*MS),count=5)
    add('adjustment_error','SMB','eligible',fail=1)
    for r in observations['diagnostic']:
        add('path15_'+str(r['probe']),'JMB','offset',x=wire(BASE+r['t2_floor_ns']),y=wire(BASE+r['t3_floor_ns']),
            d=BASE+r['t4_ns'],now=BASE+r['t4_ns']+r['read_lag_ns'],
            delay=r['root_delay_units'],disp=r['root_dispersion_units'])
    return expected

def review(t):
    """Necessary conditions on tuples of simulated evidence, not a production guard.
    T1, T4 and decision time are exact fixture instants. Real bounds require
    outward rounding, new live witnesses and a deadline enforced at the effect.
    """
    if not (t['peer'] and t['nonce'] and t['pending']): return 'identity'
    if not (t['first_ack'] and t['second_ack'] and t['current_epoch'] and t['confirmed_at'] < t['a']): return 'activation'
    tail=t['age_to_effect']
    if not (t['tx_known'] and t['stamp'] and t['now_known'] and t['continuity']
            and type(tail) is int and tail>=0): return 'unknown'
    a,d,now=t['a'],t['d'],t['now']
    if not a<d<=now: return 'unknown'
    if d-a>=1300*MS: return 'wire_age'
    if now-a>=1300*MS: return 'decision_age'
    if now+tail-a>=1300*MS: return 'effect_age'
    if not 0<now+tail-t['anchor']<2400*NS: return 'anchor'
    units=t['delay']+2*t['disp']
    if units>5*131072: return 'root'
    x,y=ns_floor(t['x']),ns_floor(t['y'])
    if not 0<x<=y or y-x>d-a: return 'unknown'
    error=3*MS+(units*NS+131071)//131072
    lo,hi=y-d-error,x+1-a+error
    co,ci=x+y-a-d-2*error,x+y+2-a-d+2*error
    if not (-250*MS<lo<=hi<250*MS and -500*MS<co<=ci<500*MS): return 'offset'
    return 'eligible'

def experiment(src,path):
    observations=json.loads(pinned(path,'6db9f01fc32731507c5391374428ac9856cfb3fb2f7300f9202648315c5bf8ac'))
    assert observations['accepted_after']==1 and observations['service_replies_delivered']==0
    fixtures=cases(observations)
    fields='a x y d now stamp nonce peer pending fail count delay disp'.split()
    data=''.join(' '.join(str(f[k]) for k in fields)+'\n' for f,_,_ in fixtures.values())
    results=[]
    with tempfile.TemporaryDirectory(dir=ROOT) as td:
        for opt in ('-O0','-O2'):
            runner,_=build(src,Path(td),opt)
            results.append(runner(data).splitlines())
    assert len(results[0])==len(fixtures) and results[0]==results[1]
    rows=[]
    for (name,(f,expected,decision)),line in zip(fixtures.items(),results[0],strict=True):
        trace,rc,errors,total,spike,sync=line.split()
        assert trace==expected and review(f)==decision,(name,trace,review(f))
        assert int(total)==f['count']+int(trace!='-') and int(spike)==0
        assert int(errors)==int(name in ('missing_t4','adjustment_error'))
        assert int(sync)==int(trace!='-') and (int(rc)<0)==(name in ('missing_t4','root_distance'))
        rows.append(dict(case=name,trace=trace,errors=int(errors),offline_criterion=decision))
    print(json.dumps(dict(stage='CLOCKRECV16',modes=['-O0','-O2'],matched=len(rows),rows=rows),indent=2))
if __name__=='__main__' and sys.argv[1:2]!=['compile']:
    if len(sys.argv)!=3: raise SystemExit('usage: verify_receiver.py SOURCE_DIR PATH15_JSON')
    experiment(Path(sys.argv[1]),Path(sys.argv[2]))
