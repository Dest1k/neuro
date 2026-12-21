# Loaded by the transient controller only. Reopening does not import this code.
import ipaddress,socket,select,ctypes as ct,struct,fcntl,mmap
address=ac.addr
nft='/usr/sbin/nft'
unit48=UNIT+'.service'
def need(ok,message):
 if not ok: raise RuntimeError(message)
def identities():
 assert sha(P('/proc/sys/kernel/random/boot_id').read_bytes())==CONFIG['boot']
 assert sha(P('/etc/machine-id').read_bytes().strip())==LOCAL['instance']
 assert sha(P('/example/gateway.py').read_bytes())==ORIG
 for name,expected in CONFIG['services'].items():
  values=dict(line.split('=',1) for line in text('systemctl','show',name,'-p',','.join(expected)).splitlines())
  assert values==expected
 for pid,birth in BIRTHS:
  rec=P('/proc',str(pid),'stat').read_text().rsplit(')',1)[1].split()
  assert int(rec[19])==birth and rec[0] not in ('X','Z')
 store.ensure_clean()
 gate=store.read()
 assert gate.mode=='service' and gate.owner==CONFIG['services']['server-model']['InvocationID'] and gate.seq==57
 assert not os.path.lexists(h.home/'inflight')
 assert ac.verify(ac.p)==ac.verify(w/'profile.saved')
 assert P('/example/stock-marker').is_file()
def stock(final=True):
 s=ac.status()
 status_ok(s)
 if s['benchmark_hold'] or s['gpu_unknown'] or s['unknown'] or s['miner_resume_hold']:return False
 if not s['miner_running'] or s['srb_state']!='running':return False
 if final and (s['miner_paused'] is not False or b.frozen()!=0):return False
 identities()
 return resumed()>1 and sp.run(['pgrep','-x','neuro_miner'],stdout=sp.DEVNULL,timeout=2).returncode==1
def topology():
 acl()
 assert not os.path.lexists('/example/maintenance-marker')
 assert not any('solmaint' in row for row in text(nft,'list','tables').splitlines())
 assert not text('ss','-Htan','sport','=',':31234')
 groups48(False)
 for group in ('system.slice/qemu-guest-agent.service','system.slice/example-stock.service','system.slice/'+UNIT+'.service'):
  assert (P('/sys/fs/cgroup')/group).is_dir()
  readers48.append(group)
 assert P('/proc/self/cgroup').read_text().strip()=='0::/'+readers48[-1]
def collector(plan):
 global METRICS
 METRICS=plan['metrics']
 obs=MetricsRead()
 try:
  assert obs.fd is not None
  expected='user.slice/user-64123.slice/'+obs.scope
  assert P('/proc',str(METRICS[0]),'cgroup').read_text().strip()=='0::/'+expected
  return expected
 finally:
  os.close(obs.fd)
def connections():
 return front(text('ss','-atnpeiOH','sport','=',':30000'),address,PROXY)
def rules(peers,scope):
 basic=filter48(tag,address,'127.0.0.1',backend48,readers48,proxy48,92000)
 return boundary(basic,tag,peers,scope)
def direct():
 assert paired_window48(sample48,time.monotonic_ns)[0]
def intake(plan):
 assert not os.path.lexists(d/'REVOKE') and stock(False)
 topology()
 scope=collector(plan)
 assert not any(d.glob(plan['issue']+'*'))
 assert text('systemctl','show','example-trial-'+plan['issue'],'-p','ActiveState','--value')=='inactive'
 assert not ac.status()['unknown']
 # Check syntax in advance. No application and no countdown at this point.
 ncheck(rules({},scope),True)
 direct()
 return scope
def cut_and_drain(plan,scope):
 watcher=Admission()
 try:
  count=watcher.count()
  prior=connections()
  direct()
  config=rules(prior,scope)
  ncheck(config,True)
  assert collector(plan)==scope
  assert not ac.status()['unknown']
  live=connections()
  assert prior==live and watcher.count()==count and not watcher.watch(0)
  begin=commit(len(prior))
  ncheck(config)
  assert now()<begin+3*NS
  assert not watcher.watch(0) and watcher.count()==count
  record('cut',dict(at=now(),count=len(prior)))
  while now()<begin+12*NS:
   require_active()
   assert not watcher.watch(0) and watcher.count()==count
   # Wait out closing TCP states. Nothing may enter the gateway during
   # this drain. All previously accepted sockets must disappear.
   prior=during(text('ss','-atnpeiOH','sport','=',':30000'),address,PROXY,prior)
   if not prior and tcp28() and not connections():
    state=demand()
    if not state['complete'] or state['unknown']:raise RuntimeError('uncertain drain')
    if not any(state[k] for k in ('clients','active','queued','frozen','paused','busy')):
     clear26(state)
     direct()
     assert not connections() and tcp28() and collector(plan)==scope
     assert not watcher.watch(0) and watcher.count()==count
     assert now()<begin+13*NS and stock()
     require_active()
     record('drained',dict(at=now(),start=begin,gen=generations(ac.status())))
     return begin
   assert not watcher.watch(150)
  raise TimeoutError('no delivery margin')
 finally:
  watcher.close()
