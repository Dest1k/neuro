# SPDX-License-Identifier: MIT
"""Return a sealed negative dry result only for the open, pre-fixture jobs probe."""

from textwrap import indent


def _once(source, old, new):
    if source.count(old) != 1:
        raise ValueError("unexpected dry refusal boundary")
    return source.replace(old, new, 1)


def adapt_dry(src: str) -> str:
    """Apply after jobs.probes. Other failures still reach the guest error handler."""
    probe = "g['gatecheck'](False,probe_end=_probe_end)"
    start = src.index("\n" + probe + "\n") + 1
    end = start + len(probe) + 1
    if src.count(probe) != 1 or not src[end:].startswith("_phase='before-exchange'\n"):
        raise ValueError("unexpected probe order")
    changed = src[:start] + "try:\n " + probe + """
except g['JobBusy241']:
 assert [base.stat().st_dev,base.stat().st_ino]==identity
 assert {f.name for f in base.iterdir()}==set(spec)|{'origin.json'}
 assert not os.path.lexists(g['swap'])
 pin=bound_origin()
 assert pin==g['ORIGIN_PIN']
 print(json.dumps(dict(busy=True,jobs=g['o']['jobs'],identity=identity,origin_sha256=pin),allow_nan=False))
else:
""" + indent(src[end:], " ")
    compile(changed, "<dry>", "exec", dont_inherit=True)
    return changed


# Only this shape goes through the normal refused path in receiver/exchange.
# Raw faults, lost replies and unverified transport intents remain unconfirmed.
_BUSY = """
def dry_busy241(value):
    return (type(value) is dict and value.keys()=={'busy','jobs','identity','origin_sha256'}
            and value['busy'] is True and valid_jobs241(value['jobs'])
            and type(value['identity']) is list and len(value['identity'])==2
            and all(type(n) is int and n>0 for n in value['identity'])
            and type(value['origin_sha256']) is str
            and re.fullmatch('[a-f0-9]{64}',value['origin_sha256']) is not None)

"""


def adapt(controller: str) -> str:
    """Keep normal audit, clean, retirement and single-dispatch checks in charge."""
    if "def valid_jobs241(" not in controller:
        raise ValueError("missing jobs validation")
    signature = "def diagnose(step,value):\n    if type(value) is not dict:return report(step,'protocol')\n"
    controller = _once(controller, signature, _BUSY + signature + """    if step=='dry' and 'busy' in value:
        if not dry_busy241(value):return report(step,'protocol')
        return report(step,'refused','first-health')
    if step in ('dry','ready') and 'jobs' in value:
        if not valid_jobs241(value['jobs']):return report(step,'protocol')
        value={k:v for k,v in value.items() if k!='jobs'}
""")
    start = controller.index("    assert dry['same'] is True\n")
    ready = "    pre=request('ready',bundle.build('ready',identity),25) if allowed else None\n"
    stop = controller.index(ready, start)
    old = controller[start:stop]
    controller = _once(controller, old + ready, """    busy='busy' in dry
    if busy:
        assert dry_busy241(dry) and dry['identity']==identity
        assert dry['origin_sha256']==digest(bundle._origin.encode())
        allowed=False
    else:
""" + indent(old, "    ") + """    pre=None
    if allowed:
        code=bundle.build('ready',identity)
        assert code.count('_wait_jobs=False')==1
        if 'jobs' not in dry:
            code=code.replace('_wait_jobs=False','_wait_jobs=True',1)
        pre=request('ready',code,25)
""")
    origin = "    assert json.dumps(audit['rows']['origin'],sort_keys=True,allow_nan=False)==bundle._origin\n"
    controller = _once(controller, origin, origin + """    if busy:
        assert audit['hashes']=={**bundle.spec,'origin.json':dry['origin_sha256']}
        assert audit['restricted'] is False and audit['returned']['restarted'] is False
""")
    compile(controller, "<controller>", "exec", dont_inherit=True)
    return controller
