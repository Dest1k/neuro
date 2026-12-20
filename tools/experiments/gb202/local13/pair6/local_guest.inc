# Added only to the LOCAL13 derivative. Restore never depends on a valid grant.
def boot_ns():
 return time.clock_gettime_ns(time.CLOCK_BOOTTIME)

def delta():
 left=time.monotonic_ns()
 ref=boot_ns()
 right=time.monotonic_ns()
 need(left<=right<left+10_000_000 and abs(ref-left-INITIAL)<20_000_000,'suspend or stalled clock')
 return ref-left

def local_clock():
 delta()
 need(boot()==CONFIG['boot'] and digest(P('/etc/machine-id').read_bytes().strip())==LOCAL['instance'],'identity')

def local_processes():
 local_clock()
 for pid,birth in BIRTHS:
  raw=P('/proc',str(pid),'stat').read_text().rsplit(')',1)[1].split()
  need(int(raw[19])==birth and raw[0] not in ('X','Z'),'restarted owner')

def stamp_bound(t):
 # Deadlines start at the original READY or CLEAR, even if a receipt is late.
 return dict(start=t[1]+delta(),nonce=os.urandom(24).hex(),bound=BOUND)

def active_local(n,plan):
 local_clock()
 need(plan['boot']==CONFIG['boot'] and plan['device']==LOCAL['board']['devices'][0] and
      plan['bound']==BOUND and abs(time.time()-time.monotonic()-plan['ref'])<.1,'drift')
 need(not os.path.lexists(d/'REVOKE') and not any(os.path.lexists(stamp(n,k))
      for k in ('post','release','cancel','failure','post-failure','complete')),'cancelled')

def age_limit(mark,t,span):
 delta()
 need(mark['bound']==BOUND and re.fullmatch('[a-f0-9]{48}',mark['nonce']) and
      abs(mark['start']-t[1]-INITIAL)<20_000_000 and
      0<=boot_ns()-mark['start']<span and 0<=time.monotonic_ns()-t[1]<span,'expired stage')

def ticket(plan,r,stage,proof,mark):
 return dict(role='sol',stage=stage,issue=plan['issue'],authority=plan['authority'],event=plan['event'],
             script=plan['script'],seal=plan['seal'],boot=plan['boot'],gen=plan['gen'],inv=r['inv'],
             plan=r['plan'],device=plan['device'],bound=BOUND,proof=proof,mark=mark)

def after_t(n,r,plan,go):
 # Only the exchange waits. The guarded executor retains its original cooldown.
 path=stamp(n+'-t','clear')
 until=min(r['end_ns'],read(n+'.go')['t'][1]+16*NS)
 while not path.exists():
  active_local(n,plan)
  need(time.monotonic_ns()<until,'no clearance')
  time.sleep(.015)
 active_local(n,plan)
 raw=ac.verify(path)
 rec=json.loads(raw)
 need(rec['rc']==0 and rec['observed']>1 and rec['err']==digest(b'') and
      rec['out']==digest(ac.verify(stamp(n+'-t','stdout'))) and
      rec['start']==read(n+'-t.start')['t'] and read(n+'-t.start')['go']==go,'bad clear')
 age_limit(rec['next'],rec['t'],5*NS)
 return dict(go=go,inv=r['inv'],clear=raw.decode(),start=read(n+'-t.start'))

def authorize_c(params):
 n=params['issue']
 within(params)
 plan=read(n+'.intent');r=read(n+'.ready')
 active_local(n,plan)
 inv=current(n)
 need(inv==r['inv']==params['inv'] and r['issue']==n and r['boot']==boot() and
      r['plan']==digest(ac.verify(stamp(n,'intent'))) and
      all(params[k]==plan[k] for k in ('authority','event','seal','deadline')),'C scope')
 go=digest(ac.verify(stamp(n,'go')))
 need(go==params['go']==read(n+'.granted')['go_sha'] and
      not any(os.path.lexists(stamp(n,k)) for k in ('cgrant','cgrant-new')),'spent C')
 raw=ac.verify(stamp(n+'-t','clear'));rec=json.loads(raw)
 proof=ticket(plan,r,'c',digest(raw),rec['next'])
 need(params['ticket']==proof and rec['rc']==0 and rec['observed']>1,'C challenge')
 age_limit(rec['next'],rec['t'],5*NS)
 reviewed(n,inv);pin();local_processes()
 idle_status(ac.status(),tuple(plan['gen']),True)
 need(not ac.clients(),'request')
 tmp=stamp(n,'cgrant-new')
 ac.save(tmp,b.jbytes(dict(ticket=proof,go=go,t=now())))
 active_local(n,plan)
 age_limit(rec['next'],rec['t'],5*NS)
 need(ct.CDLL(None,use_errno=True).renameat2(-100,os.fsencode(tmp),-100,
      os.fsencode(stamp(n,'cgrant')),1)==0,'C publish')
 ac.sync(d)
 return dict(inv=inv,grant=digest(ac.verify(stamp(n,'cgrant'))),ticket=proof)

def take_stage(g,stage):
 n=g.n
 plan=g.plan_id
 active_local(n,plan)
 local_processes()
 r=read(n+'.ready')
 if stage=='c':
  while not stamp(n,'cgrant').exists():
   g.check()
   need(time.monotonic_ns()<g.held_at+5*NS,'no C')
   time.sleep(.005)
 path=stamp(n,'go' if stage=='t' else 'cgrant')
 token=json.loads(ac.verify(path))
 raw=ac.verify(stamp(n,'ready') if stage=='t' else stamp(n+'-t','clear'))
 rec=json.loads(raw)
 mark=rec['local' if stage=='t' else 'next']
 if stage=='c':
  need(rec['t'][1]==g.held_at and token['go']==g.go_hash and
       rec['t'][1]<token['t'][1]<=time.monotonic_ns(),'C origin')
 proof=ticket(plan,r,stage,digest(raw),mark)
 need(token['ticket']==proof and tuple(proof['gen'])==g.gen and
      proof['inv']==current(n) and not hasattr(g,'spent_'+stage),'stage identity')
 setattr(g,'spent_'+stage,True)
 g.edge=(path,digest(ac.verify(path)),mark,rec['t'],(10 if stage=='t' else 5)*NS)
 check_edge(g)

def check_edge(g):
 path,pin_hash,mark,t,span=g.edge
 active_local(g.n,g.plan_id)
 need(digest(ac.verify(path))==pin_hash and tuple(g.plan_id['gen'])==g.gen,'changed spend')
 age_limit(mark,t,span)

def returned_check(n,params):
 # Single ordinary test after the trial has stopped and stock was verified.
 plan=read(n+'.intent')
 need(plan['authority']==params['authority'] and plan['seal']==params['seal'] and
      plan['issue']==n and plan['boot']==boot()==CONFIG['boot'],'return scope')
 info=fact(n)
 need(info['unit']=='inactive' and not info['hold'] and not info['busy'] and
      'restored' in info['tags'] and 'post-failure' not in info['tags'],'pending return')
 local_processes()
 kit.cleanuid();full()
 preview_idle(ac.status())
 need(not ac.clients() and not os.path.lexists(d/'REVOKE'),'no smoke')
 need(read(n+'.restored')['t'][1]<=time.monotonic_ns()<plan['start_ns']+225*NS,'return budget')
 save(n+'.smoke-intent',dict(t=now(),authority=params['authority']))
 row=measure58()
 verify_smoke58(row)
 out={k:row[k] for k in ('ok','http_status','prompt_tokens','completion_tokens','content_sha256')}
 save(n+'.smoke-result',out)
 return out

def resource_check(n,params):
 need(boot()==CONFIG['boot'] and read(n+'.intent')['authority']==params['authority'],'scope')
 end=min(time.monotonic_ns()+72*NS,read(n+'.intent')['start_ns']+285*NS)
 while time.monotonic_ns()<end:
  info=fact(n)
  need(info['unit']=='inactive' and not info['hold'] and info['engine']=='ready','busy')
  if info['busy'] or info['miner']!='running' or ac.clients():
   time.sleep(.65)
   continue
  local_processes()
  kit.cleanuid()
  pid=full()['miner']
  gen=preview_idle(ac.status())
  need(resumed()==pid and not ac.clients() and time.monotonic_ns()<end,'resource handback')
  return dict(ready=True,gen=gen,pid=pid,t=now(),gpu_count=len(RANKS))
 raise RuntimeError('resources pending')

def local_within(params):
 n=params['issue']
 local_processes()
 need(params['binding']==BOUND and params['issue']=='bc55-'+params['authority'][:24]
      and not os.path.lexists(d/'REVOKE'),'scope')
 if params['op']=='preview':return
 pre=params['preview'] if params['op']=='launch' else read(n+'.intent')
 active_local(n,pre)
 need(pre['t'][0]+600==params['deadline']>time.time(),'reserve')
 if params['op']=='launch':
  age_limit(pre['offer'],pre['t'],15*NS)
 else:
  need(params['op'] in ('grant','grant_c'),'unknown stage')
  if params['op']=='grant':
   r=read(n+'.ready')
   age_limit(r['local'],r['t'],9_700_000_000)
   need(params['ticket']==ticket(pre,r,'t',params['ready'],r['local']),'T proof')
