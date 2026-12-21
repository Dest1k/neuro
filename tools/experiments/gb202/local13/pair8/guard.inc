def window8(n,limit=80,reader=False):
 p=P('/example/runtime-window1')
 a=json.loads((p/'plan.json').read_bytes())
 r=json.loads((p/'drained.json').read_bytes())
 need(a['issue']==n and a['boot']==CONFIG['boot'] and 0<boot_ns()-r['start']<limit*NS,'window')
 pid=json.loads((p/'armed.json').read_bytes())
 st=P('/proc',str(pid['pid']),'stat').read_text().rsplit(')',1)[1].split()
 need(st[0] not in ('X','Z') and st[19]==pid['birth'],'gate owner')
 need(not any((p/(s+'.json')).exists() for s in ('fault','open','closing','opened','unconfirmed')),'opened')
 if reader:
  tag='solmaintp8'+n[5:17]
  line=f'insert rule ip {tag} localout ip daddr @local4 tcp dport 30000 socket cgroupv2 level 2 "system.slice/example-trial-{n}.service" counter return\n'
  sp.run(['/usr/sbin/nft','-f','-'],input=line.encode(),capture_output=True,check=True,timeout=2)
