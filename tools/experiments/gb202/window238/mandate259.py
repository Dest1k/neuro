# SPDX-License-Identifier: MIT
"""Bind a paired session to one current CONTROL and a sealed preparation kit."""
from hashlib import sha256
from pathlib import PurePosixPath

from tools.experiments.gb202.window238 import session


def _replace(text, left, right, pin, body):
    start = text.index(left)
    end = text.index(right, start)
    old = text[start:end]
    if sha256(old.encode()).hexdigest() != pin:
        raise ValueError("unexpected mandate checks")
    return session._once(text, old, body)


_CONTROL = """ eid=event+'-PAIR259'
 qr,mm,path=api['stored_message'](k,eid,'sol')
 assert path==k/'queues/sol/inbox'/(eid+'.json')
 assert qr['message']['sha256']==sha(k/'messages'/(eid+'.json'))
 assert [mm[f] for f in ('kind','sender','recipient','task_id','attempt','authority_epoch','event_id','reply_to')]==['CONTROL','astra','sol',task,1,5,eid,reply+'-JOIN252-RESULT1']
 ref=api['authenticate_raw_reference'](mm['ref'],'payload')
 assert ref==l/(eid+'.md') and sha(ref)==mm['ref']['sha256']
 assert 'received' in receipts(eid,'sol',mm)
 manifest=v81.parent/'SHA256SUMS'
 root=sha(manifest)
 assert ref.read_text().splitlines().count(root)==1
 if root!=checked259.get('root'):
  confirm(manifest)
  checked259['root']=root
"""


def adapt(text, leg, kit):
    """Keep assignment, explicit stops, current scope and independent recovery."""
    folder = PurePosixPath(kit)
    if leg not in ("A", "B") or not folder.is_absolute() or ".." in folder.parts:
        raise ValueError("invalid leg or operator path")
    name, ref = ("b49", None) if leg == "B" else ("a43", "b49")
    if (session.CHARTER_SHA256 not in text or session.SCOPE_SHA256 not in text
            or "api['command_check_stop']" not in text
            or "ns['prepare259']" not in text):
        raise ValueError("require the adapted preparation and active scope")
    # Replace the recursive queue walk, leaving the explicit revocation checks
    # immediately above it in current(). Unrelated conversations are immaterial.
    text = _replace(text, "def cohort80():", "assert p==P(",
                    "6ae01dd16dffb51710782c483b835bbfea78427f06ccb265485ef8801f808698",
                    f"v81=P({str(folder / leg)!r})\nchecked259={{}}\n")
    text = _replace(text, " assert 'received' in work1()", "def known(tag,origin):",
                    "c51e4ab706cacbcc72c1dc4a3a1197310610ab385614a8257844e5264ee5a1f8",
                    _CONTROL)
    text = _replace(text, "def reply_ok():", "def new_open():",
                    "dd00c90d50c6376f47756717241f6f9b6b7eaafb191e5935a22745eacf2d9a5b",
                    "def reply_ok():\n assert 'received' in known('JOIN252-RESULT1',event)\n return True\n")
    # Fail even when the interpreter was accidentally started with -O.
    text = "if not __debug__:raise RuntimeError('checks disabled')\n" + text
    for func, args, check in (
        ("prepare", "name,leg,ref=None", f"(name,leg,ref)=={(name, leg, ref)!r}"),
        ("run", "name", f"name=={name!r}"),
        ("deliver", "name", f"name=={name!r} and name=='b49'"),
    ):
        head = f"def {func}({args}):\n"
        text = session._once(text, head, head + f" assert {check}\n")
    compile(text, "<mandate259>", "exec", dont_inherit=True)
    return text
