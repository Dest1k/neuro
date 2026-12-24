# SPDX-License-Identifier: MIT
"""Patch the pinned gateway-only transition in memory. Never imports a live service."""

_READY = '''
def bind_reader241():
    # The independent recovery hook runs in the watch service cgroup.
    # It needs the same isolated local health read as the primary.
    proof=readrec('watch-ready')
    pid=proof['pid']
    identity241(pid,proof['unit'])
    cgroup='system.slice/'+watch+'.service'
    assert (P('/proc')/str(pid)/'cgroup').read_text().strip()=='0::/'+cgroup
    assert cgroup not in readers48
    readers48.append(cgroup)
    ncheck(mapping(120000)+finish_rules(),True)
    ncheck(mapping(120000)+handover5(100000)+restore_rules19(),True)
    watchdog()

def ready241(changed):
    # The engine is not switched. Require the original four workers, stock
    # workload, engine reply and protections before lifting the isolation.
    start=readrec('startup')
    owner53(changed)
    assert guard_data()==expected['protection']
    assert stock19()==(start['stock'],start['birth'])
    assert status19(ac.status())==(start['runtime'],start['miner'],False,0,0)
    clear26(demand())
    assert present53(shield) and present53(tag)
    rules=text(nft,'list','table','ip',tag)
    assert rules.count('reject with tcp reset')==4 and rules.count('expires')==3
    assert '@local4' in rules and '@engine' in rules
    owned_marker19()
    no_slot19()

def restored241():
    load53()
    probe=observed19(True)
    prior=proof19(readrec('startup'))
    changed=probe['generation']!=ORIGINAL_GENERATION19
    ready241(changed)
    if changed:
        eq19('pid',None,None,probe['pid']!=prior['pid'])
        eq19('revision',1,probe['revision'])
        for k in ('unknown','admitted'):eq19(k,0,probe[k])
    else:
        for k in ('admitted','revision','interval'):eq19(k,prior[k],probe[k])
        progress19(prior,probe)
    eq19('at',None,None,probe['at']>prior['at'])
    final=observed19(True)
    for k in ('pid','generation','revision','interval','admitted','unknown'):
        eq19(k,probe[k],final[k])
    assert final['at']>probe['at']
    if have('back'):
        pinned=readrec('back')
        for k in ('pid','generation','revision','interval','admitted','unknown'):
            eq19(k,pinned[k],final[k])
    else:
        rec('back',**final)
'''


def once(source, old, new):
    if source.count(old) != 1:
        raise ValueError(f"unmatched source fragment {old[:38]}")
    return source.replace(old, new, 1)


def adapt(source):
    start = source.index("  if not have('back'):", source.index('def restore53():'))
    end = source.index('\n open53()\ndef snapshot3(', start)
    if "except Exception as exc:" not in source[start:end]:
        raise ValueError("unrecognized historical rollback")
    source = source[:start] + "  restored241()" + source[end:]
    source = once(source, 'def restore53():', _READY + '\ndef restore53():')
    source = once(source, " arm58()\n watchdog()\n ncheck(guard())",
                  " arm58()\n bind_reader241()\n ncheck(guard())")
    source = once(source, ' first_response3(snap)\n watchdog()',
                  ' first_response3(snap)\n ready241(True)\n watchdog()')
    # A missing marker after a prior, proven open is cleanup only. Never
    # re-close the service or replay the switch if the acknowledgment was lost.
    source = once(source, " if have('halt') and not have('committed') and not have('opened'):",
                  """ if (have('halt') and not have('committed') and not have('opened')
     and not (have('back') and not os.path.lexists(marker))):""")
    # Keep route and responder until the marker and redirection are both gone.
    source = once(source, " attempt('marker',lambda:remove55('marker',marker))",
                  " remove55('marker',marker)")
    source = once(source, " attempt('redirect',redirect)", " redirect()")
    compile(source, "<rollback>", "exec")
    return source
