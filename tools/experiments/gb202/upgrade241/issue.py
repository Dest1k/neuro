# SPDX-License-Identifier: MIT
"""Specialize the pinned private issue fragment in memory. No operator entry."""
from hashlib import sha256


SOURCE_SHA256 = "037e44c334b8084dfafbc2e267fe40cfed85e1a4d0679a910ba9b3d84893c616"
SESSION_SHA256 = "7b777a1d98a69041242b0ca2b2b1a62444a4d4344efb1a1b32b34ea6dac2acb9"
REVIEW_SHA256 = "f0f1c38f00d885d091eac27356132e2794eafa44cf7c741d6d2e3f5ce6303c6e"
CHARTER_SHA256 = "5b98e44a087bedc1982099f0fecbce1e40f20f36f6fde65015ced99b5f7dddfc"
SCOPE_SHA256 = "cd5f123d224d7e99245434b94949baf539a44514be7c860628422975706d9d69"
ORIGINAL_SHA256 = "e047d8d929bfbb1be9ebe7db8b9b6e3376f3b0ab0f165197a55f2b1cb3f7eac5"
ISOLATED_SHA256 = "5207a009c7edc7343f964c2fb2aa6eceea04d819f7ca8c0ba54db9a600a437e3"


# The private review supplies the pinned ledger, entry and operator API
# digests. Read its literals only. Never invoke snapshot or import its helpers.
_BOOTSTRAP = '''
    review=ast.parse(read(scale/'scope238/review.py',REVIEW241))
    closed,=[ast.literal_eval(n.value) for n in review.body if isinstance(n,ast.Assign)
             and getattr(n.targets[0],'id',None)=='CLOSED']
    def expected(expr):
        test,=[n.test for n in ast.walk(review) if isinstance(n,ast.Assert)
               and isinstance(n.test,ast.Compare) and ast.unparse(n.test.left)==expr]
        return ast.literal_eval(test.comparators[0])
    peer_pin=expected('sha(read(peer))')
    entry_pin=expected("sha(read(SCALE / 'entry.json'))")
    assert all(re.fullmatch('[a-f0-9]{64}',v) for v in (closed,peer_pin,entry_pin))
    read(TEAM/'bin/friday_kimi_peer.py',peer_pin)
    read(scale/'entry.json',entry_pin)
    # Keep the authenticated session bootstrap and the live checks on its
    # mandate, role, explicit stop state and cancellation files. The two
    # document pins below replace the session's earlier active revision.
    body=ast.parse(raw).body
    last,=[i for i,n in enumerate(body) if isinstance(n,ast.Assign)
           and getattr(n.targets[0],'id',None)=='msgHash']
    active,=[n for n in body if isinstance(n,ast.FunctionDef) and n.name=='current']
    prior,=[i for i,n in enumerate(active.body) if isinstance(n,ast.Assert)
            and ast.unparse(n.test).startswith('sha(ch) ==')]
    active.body=active.body[:prior]
    selected=ast.Module(body=body[:last+1]+[active],type_ignores=[])
    exec(compile(selected,str(src),'exec'),ctx)
    ctx.update(closed241=closed,entry241=entry_pin,peer241=peer_pin)
'''


_CURRENT = r'''
def current241(s):
    read(s.ch,CHARTER241)
    read(s.scope,SCOPE241)
    read(s.p/'entry.json',s.entry241)
    read(TEAM/'bin/friday_kimi_peer.py',s.peer241)
    s.current()

def predecessor241(s):
    # The pinned ledger includes the B48 closure and the worker return.
    ledger=read(s.ledger,s.closed241)
    assert not os.path.lexists(s.pending)
    assert not any(LOCAL.glob('spent-S26-G02-*.json'))
    last=s.p/'b48'
    def recorded(name):
        data=read(last/name)
        assert data.endswith(b'\n') and data[:-1] in ledger.splitlines()
        row=json.loads(data)
        assert row['assignment']==s.event and row['authority']==s.msgHash
        return row
    issued=recorded('issued.json')
    closed=recorded('closed.json')
    worker=recorded('worker-closed.json')
    operation=issued['operation']
    assert re.fullmatch('S26-B48-[a-f0-9]{12}',operation)
    assert issued['issued'] is True and issued['leg']==closed['leg']=='B'
    assert issued['binding']==s.sha(last/'binding.json') and issued['version']==closed['version']
    assert operation==closed['operation']==worker['operation']
    assert closed['spent'] and closed['service_verified'] and closed['slot_released']
    assert closed['final_gateway']['open'] and closed['final_gateway']['revision']==REVISION241
    assert closed['retirement']==s.sha(last/'retire/slot.closed.json')
    slot=s.get(last/'retire/slot.closed.json')
    assert slot['service_available'] and slot['slot_released'] and slot['remaining']==0
    spent=LOCAL/('spent-'+operation+'.json')
    assert spent.stat().st_nlink==1 and s.sha(spent)==slot['spent_preserved']
    assert worker['previous']==s.sha(last/'closed.json')
    assert worker['worker_restored'] and worker['service_verified'] and worker['remaining']==0
    assert worker['proof']==s.sha(last/'worker-retire/returned.json')
    returned=s.get(last/'worker-retire/returned.json')
    # total counts archived bytes. The worker closure records remaining work.
    assert returned['ok'] and all(returned['verified'][key] is True
                                  for key in ('missing','released','independent'))
    assert returned['receipt']==s.sha(last/'worker-retire/dispose.json')

def result241(s,tag):
    eid=s.reply+'-'+tag
    q,m,path=s.api['stored_message'](TEAM,eid,'astra')
    assert path==TEAM/'queues/astra/inbox'/(eid+'.json')
    assert q['message']['sha256']==s.sha(TEAM/'messages'/(eid+'.json'))
    assert (m['kind'],m['sender'],m['recipient'],m['task_id'],m['attempt'],m['authority_epoch'],
            m['event_id'],m['reply_to'])==('CONTROL','sol','astra',s.task,1,5,eid,s.event)
    payload=s.api['authenticate_raw_reference'](m['ref'],'payload')
    assert s.sha(payload)==m['ref']['sha256']
    assert 'received' in s.receipts(eid,'astra',m)

def mandate(s,version):
    current241(s)
    result241(s,'SCOPE238-RESULT1')
    original,_=control241(s,s.event+'-UPGRADE241','SCOPE238-RESULT1')
    assert original==ORIGINAL241
    result241(s,'UPGRADE241-CHECK1')
    fixed,ref=control241(s,s.event+'-UPGRADE241-FIX1','UPGRADE241-CHECK1')
    assert version!=ISOLATED241 and re.fullmatch('[a-f0-9]{64}',version)
    assert re.search(r'(?<![a-fA-F0-9])'+version+r'(?![a-fA-F0-9])',ref.read_text())
    assert not os.path.lexists(TEAM/'messages'/(s.reply+'-UPGRADE241-RESULT1.json'))
    return fixed

'''


def _edit(text, old, new):
    if text.count(old) != 1:
        raise ValueError("unexpected issue fragment")
    return text.replace(old, new, 1)


def _section(text, start, stop, replacement):
    a = text.index(start)
    b = text.index(stop, a + len(start))
    return _edit(text, text[a:b], replacement)


def adapt(source: str, revision: int, prepare_s: int, total_s: int) -> str:
    """Return G02 issue.inc. The caller supplies the original, unmodified UPGRADE103."""
    if type(source) is not str or sha256(source.encode()).hexdigest() != SOURCE_SHA256:
        raise ValueError("unexpected issue.inc source")
    if (any(type(n) is not int for n in (revision, prepare_s, total_s))
            or not 0 < revision < 2**63 or prepare_s <= 16 or total_s <= 0):
        raise ValueError("invalid revision or insufficient issue budget")
    issue_s = prepare_s + total_s
    constants = (
        f"REVIEW241={REVIEW_SHA256!r}\nCHARTER241={CHARTER_SHA256!r}\nSCOPE241={SCOPE_SHA256!r}\n"
        f"ORIGINAL241={ORIGINAL_SHA256!r}\nISOLATED241={ISOLATED_SHA256!r}\n"
        f"REVISION241={revision}\nPREPARE241={prepare_s}\nTOTAL241={total_s}\n"
        f"ISSUE241={issue_s}\n\n"
    )
    text = _section(source, "    raw=read(src,", "    ctx=",
                    f"    raw=read(src,{SESSION_SHA256!r})\n")
    text = _edit(text, "    exec(compile(raw,str(src),'exec'),ctx)\n", _BOOTSTRAP)
    text = _edit(text, "    return s\n", (
        "    assert (s.ledger,s.op,s.pending)==(OPS/'ledger.jsonl',OPS/'OPERATOR.md',LOCAL/'gpu0-inflight.json')\n"
        "    assert s.scope==TREE/'docs/gb202-clockaccess42-20261219.md'\n"
        "    return s\n"
    ))
    text = _section(text, "def mandate(s,version):", "    q,m,path=s.api['stored_message']",
                    _CURRENT + "def control241(s,eid,tag):\n")
    text = _section(text, "    assert version in ref.read_text()", "def issue(version,operator):",
                    "    assert 'received' in s.receipts(eid,'sol',m)\n"
                    "    return q['message']['sha256'],ref\n\n")
    text = _section(text, "    before='", "    verified=mandate(",
                    "    before=s.closed241\n    assert s.sha(s.op)==operator\n    predecessor241(s)\n")
    text = _section(text, "    assert s.new_open()", "    save(root/'intent.json'",
                    "    predecessor241(s)\n    assert not os.path.lexists(spend)\n")
    text = constants + text
    for old, new in (("astra-scale26-upgrade103", "astra-scale26-upgrade241-fix1"),
                     ("astra-scale26-exit96", "astra-scale26-cadence225-w32"),
                     ("UPGRADE103", "UPGRADE241"), ("G01", "G02"), ("g01", "g02")):
        text = text.replace(old, new)
    text = _edit(text, "previous_revision=88", "previous_revision=REVISION241")
    text = _edit(text, "deadline=origin+300*NS", "deadline=origin+ISSUE241*NS")
    text = _edit(text, "budget_s=300", "budget_s=ISSUE241")
    text = _edit(text, "limit=300", "limit=TOTAL241")
    guard = "assert deadline-clock()>=(TOTAL241+16)*NS"
    text = _edit(text, "assert deadline-clock()>6*NS", guard)
    text = _edit(text, "    ledger_hash=s.append_record(",
                 "    " + guard + "\n    ledger_hash=s.append_record(")
    text = _edit(text, "        return exchange(folder,remote,name,code,timeout)",
                 "            " + guard + "\n        return exchange(folder,remote,name,code,timeout)")
    compile(text, "<issue241>", "exec")
    return text
