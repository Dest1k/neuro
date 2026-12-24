# SPDX-License-Identifier: MIT
"""Specialize the closed FIX1 release for one new, independently bound transition."""

import ast
from io import StringIO
from pathlib import Path
import tokenize
import runpy

build241 = runpy.run_path(str(Path(__file__).with_name("build.py")))
part = build241["part"]
digest = build241["digest"]
once = part("restore").once
BASE = "d57f27d988bf893d1dcc94cbbfc1e21e8bacd8f467f6d1469c284da19270c63c"
CLOSED = "ef11989f0712019915ecb6914a28342ec78853a029c00c523d24dedcacfb2a83"
REPLY = "796ecefd70b823c7982bcadbaa388cc2a9ab98f2f60835462687a227984208f7"

_PREDECESSOR = """
def predecessor241(s):
    ledger=read(s.ledger,s.closed241)
    assert not os.path.lexists(s.pending) and not any(LOCAL.glob('spent-S26-G03-*.json'))
    previous=s.p/'g02'
    issued=read(previous/'issued.json')
    closed=read(previous/'closed.json')
    assert ledger.endswith(issued+closed)
    i,c=map(json.loads,(issued,closed))
    assert i['assignment']==c['assignment']==s.event and i['authority']==c['authority']==s.msgHash
    assert c['previous']==digest(issued) and i['version']==c['version']==BASE247
    assert c['spent'] and c['service_verified'] and c['slot_released']
    assert not any(c[k] for k in ('restricted','submitted','committed','hardware_trial','model_requests'))
    slot=json.loads(read(previous/'retire/slot.closed.json',c['retirement']))
    assert slot['service_available'] and slot['slot_released'] and slot['remaining']==0
    operation=slot['operation']
    assert operation==c['operation']==i['operation'] and re.fullmatch('S26-G02-[a-f0-9]{12}',operation)
    spent=LOCAL/('spent-'+operation+'.json')
    assert spent.stat().st_nlink==1 and s.sha(spent)==slot['spent_preserved']
    assert slot['outcome']==c['proof']==s.sha(previous/'issue/confirmed.json')
    result=json.loads(read(previous/'issue/clean.json',slot['return_check']))['data']
    assert result['gone'] and result['clean'] and result['protection']
    assert result['health']==[200,200,401] and result['returned']['digest']==c['installed']
    assert not result['returned']['restarted'] and set(result['rows'])=={'origin'}
    assert result['resources']['revision']==REVISION241

"""

_MANDATE = r"""
def mandate(s,version):
    current241(s)
    result241(s,'UPGRADE241-RESULT1')
    assert s.sha(TEAM/'messages'/(s.reply+'-UPGRADE241-RESULT1.json'))==REPLY247
    fresh,ref=control241(s,s.event+'-CLEAR247','UPGRADE241-RESULT1')
    assert version not in (ISOLATED241,BASE247) and re.fullmatch('[a-f0-9]{64}',version)
    assert re.search(r'(?<![a-fA-F0-9])'+version+r'(?![a-fA-F0-9])',ref.read_text())
    assert not os.path.lexists(TEAM/'messages'/(s.reply+'-CLEAR247-RESULT1.json'))
    return fresh

"""

_PREFLIGHT = """
def clear_jobs247(folder,label):
    # This read is outside the operation directory. No reservation, staging,
    # operating changes or admission effects occur on a busy or unknown result.
    def empty(row):
        return (type(row) is dict and type(row.get('count')) is int and
                row=={'class':'none','state':'none','count':0})
    def receive(path,name,record):
        assert path==folder
        if name==label+'.intent':
            assert record['sha256']==digest(QUERY247.encode())
        else:
            assert name==label
            assert valid_jobs241(record['data']) or empty(record['data'])
        save(path/(name+'.json'),record)
    query=connection(folder,receive)
    row=query(label,'guest',QUERY247,6)
    if not (empty(row) or valid_jobs241(row)):
        raise Unconfirmed('unconfirmed read, inspect before proceeding')
    assert json.loads(read(folder/(label+'.intent.json')))['sha256']==digest(QUERY247.encode())
    assert json.loads(read(folder/(label+'.json')))['data']==row
    return row

"""


def adapt(text, query):
    compile(query, "<queue-read>", "exec")
    edits = [
        ("astra-scale26-upgrade241-fix1", "astra-scale26-clear247"),
        ("ctx.update(closed241=closed,", "ctx.update(closed241=CLOSED247,"),
        ("def connection(folder):", "def connection(folder, receive=receiver):"),
        ("save=lambda name,data:receiver(folder,name,data)",
         "save=lambda name,data:receive(folder,name,data)"),
        ("root=s.p/'g02'", "root=s.p/'g03'"),
        ("scale26/g02/issue", "scale26/g03/issue"),
        ("operation='S26-G02-'", "operation='S26-G03-'"),
        ("tag='SCALE26-G02'", "tag='SCALE26-G03'"),
        ("tag='SCALE26-G02-CLOSED'", "tag='SCALE26-G03-CLOSED'"),
        ("    guard(before)\n    root.mkdir", """    guard(before)
    queue=clear_jobs247(s.p/'upgrade241','queue-'+generation)
    if queue['count']:
        return dict(issued=False,submitted=False,jobs=queue)
    guard(before)
    predecessor241(s)
    assert deadline-clock()>=(TOTAL241+16)*NS
    root.mkdir"""),
    ]
    for old,new in edits:
        text=once(text,old,new)
    for begin,end,replacement in (
            ("def predecessor241(s):","def result241(",_PREDECESSOR),
            ("def mandate(s,version):","def control241(",_MANDATE)):
        text=once(text,text[text.index(begin):text.index(end)],replacement)
    pins=f"BASE247={BASE!r}\nCLOSED247={CLOSED!r}\nREPLY247={REPLY!r}\nQUERY247={query!r}\n"
    text=once(text,"def issue(version,operator):",pins+_PREFLIGHT+"def issue(version,operator):")
    compile(text,"<clear247>","exec")
    return text


def compact_job(text):
    """Keep source locations and executable tokens in the private job."""
    lines=text.splitlines(keepends=True)
    for tok in tokenize.generate_tokens(StringIO(text).readline):
        if tok.type==tokenize.COMMENT and not tok.line[:tok.start[1]].strip():
            if tok.start[0]>2 and "SPDX" not in tok.string and "copyright" not in tok.string.lower():
                lines[tok.start[0]-1]="\n"
    packed="".join(lines)
    if ast.dump(ast.parse(packed),include_attributes=True)!=ast.dump(ast.parse(text),include_attributes=True):
        raise ValueError("compact job changed executable locations")
    return packed


def build(base):
    files=build241["inputs"](base,"release.sha256",BASE)
    jobs,early=part("jobs"),part("early")
    job="release/job.py"
    previous=digest(files[job].encode())
    files[job]=compact_job(jobs.adapt(files[job]))
    files["release/post.py"]=once(files["release/post.py"],previous,digest(files[job].encode()))
    files=jobs.probes(files)
    files["release/dry.inc"]=early.adapt_dry(files["release/dry.inc"])
    files["controller.py"]=early.adapt(adapt(files["controller.py"],jobs.PRECHECK))
    data={name:content.encode() for name,content in files.items()}
    for name in data:
        if name.endswith(".py"):
            compile(data[name],name,"exec")
    manifest="".join(f"{digest(data[name])}  {name}\n" for name in sorted(data)).encode()
    return data,manifest
