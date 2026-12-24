# SPDX-License-Identifier: MIT
"""Generate the BOOTTIME watch for the pinned upgrade job, without loading it."""
import ast
from hashlib import sha256


SOURCE_SHA256 = "ff523b900708f198f7152d579ee3e3beec973e4b05ba9b62337b99bb1bc2fa4f"


# The transient unit owns the waiting process. Its separate stop hook runs
# after the waiter exits, including startup failure, signal and runtime timeout.
_LAUNCH = r'''
def watch_args241(args):
    def replace(name, seconds):
        prefix = '--property=' + name + '='
        index, = [i for i, value in enumerate(args) if value.startswith(prefix)]
        args[index] = prefix + str(seconds) + 's'
    assert 0 < APPLY58 + STOP58 < ALARM58 and RESCUE58 > ALARM58
    replace('RuntimeMaxSec', ALARM58 + STOP58)
    replace('TimeoutStopSec', RESCUE58)
    # A stuck waiter must not consume the long timeout reserved for its hook.
    args.append('--property=KillSignal=SIGKILL')
    command = [*ticket(), 'watchpost']
    assert all(v and v.isascii() and v.isprintable() and not set('%$') & set(v)
               for v in command)
    args.append('--property=ExecStopPost=' + ' '.join(json.dumps(v) for v in command))
'''


_CLOCK = r'''
def due241():
    return epoch58() + ALARM58 * 10**9

def read241(pid, fd, due):
    assert type(pid) is int and pid > 1 and type(fd) is int and fd >= 0
    before = bt()
    info = P(f'/proc/{pid}/fdinfo/{fd}').read_text()
    after = bt()
    def field(name, pattern):
        value, = re.findall('^' + name + r':[ \t]*' + pattern + r'[ \t]*$', info, re.M)
        return value
    assert int(field('clockid', r'(\d+)')) == time.CLOCK_BOOTTIME
    assert int(field('settime flags', r'([0-9a-f]+)'), 16) == 1
    assert int(field('ticks', r'(\d+)')) == 0
    def ns(key):
        sec, sub = map(int, field(key, r'\((\d+),[ \t]*(\d+)\)'))
        assert sub < 10**9
        return sec * 10**9 + sub
    remain = ns('it_value')
    assert ns('it_interval') == 0 and remain > 0
    assert 0 <= after-before < 50_000_000 and after < due
    assert before + remain <= due <= after + remain

def identity241(pid, unit_id):
    unit_name = watch + '.service'
    assert re.fullmatch('[a-f0-9]{32}', unit_id)
    values = ctl('show',unit_name,'-p','ActiveState','-p','SubState','-p','MainPID',
                 '-p','InvocationID','-p','ExecStopPost',timeout=2).splitlines()
    state = dict(line.split('=',1) for line in values)
    assert len(state) == len(values) == 5
    assert state['ActiveState']=='active' and state['SubState']=='running'
    assert state['MainPID']==str(pid) and state['InvocationID']==unit_id
    assert 'watchpost' in state['ExecStopPost']

def alarm_due58():
    proof = readrec('watch-ready')
    due = due241()
    assert type(proof['due']) is int and proof['due'] == due
    assert epoch58() <= proof['t'][1] <= bt() < due
    identity241(proof['pid'],proof['unit'])
    read241(proof['pid'],proof['fd'],due)
    identity241(proof['pid'],proof['unit'])
    assert bt() < due and not have('rescue-start')
    return due

def wait241(lib, fd, due):
    channel = lib.inotify_init1(os.O_CLOEXEC | os.O_NONBLOCK)
    if channel < 0:
        raise OSError(ctypes.get_errno(),'inotify')
    try:
        if lib.inotify_add_watch(channel,os.fsencode(base),0x100 | 0x80) < 0:
            raise OSError(ctypes.get_errno(),'inotify watch')
        poll = select.poll()
        for handle in (channel,fd):
            poll.register(handle,select.POLLIN)
        # Subscribe before looking for release. No wakeup can renew the alarm.
        while not have('released'):
            for handle, events in poll.poll():
                assert events == select.POLLIN
                if handle == fd:
                    expired = os.read(fd,8)
                    assert struct.unpack('=Q',expired)==(1,) and bt() >= due
                    return
                assert handle == channel
                if not os.read(channel,65536):
                    raise EOFError('inotify closed')
    finally:
        os.close(channel)

def rescue58():
    integrity()
    due = due241()
    lib = ctypes.CDLL(None,use_errno=True)
    lib.timerfd_create.argtypes = [ctypes.c_int,ctypes.c_int]
    lib.timerfd_settime.argtypes = [ctypes.c_int,ctypes.c_int,ctypes.c_void_p,ctypes.c_void_p]
    fd = lib.timerfd_create(time.CLOCK_BOOTTIME,os.O_CLOEXEC)
    assert fd >= 0
    try:
        spec = (ctypes.c_long*4)(0,0,*divmod(due,10**9))
        if lib.timerfd_settime(fd,1,ctypes.byref(spec),None) != 0:
            raise OSError(ctypes.get_errno(),'timerfd_settime')
        read241(os.getpid(),fd,due)
        rec('watch-ready',pid=os.getpid(),unit=os.environ['INVOCATION_ID'],fd=fd,due=due)
        wait241(lib,fd,due)
    finally:
        os.close(fd)

def watchpost241():
    # An early exit must revoke the primary before waiting on its mutex.
    # A completed release still needs the two ordinary recovery records.
    clean = False
    try:
        rec('rescue-start')
        clean = (os.environ.get('SERVICE_RESULT')=='success' and
                 os.environ.get('EXIT_CODE')=='exited' and os.environ.get('EXIT_STATUS')=='0'
                 and have('watch-ready') and have('released'))
    finally:
        if not clean:
            perform('postapply')
    assert have('released')
    rec('rescue-end')
'''


def _once(source, old, new):
    if source.count(old) != 1:
        raise ValueError("unexpected clock anchor")
    return source.replace(old, new, 1)


def adapt(source: str) -> str:
    """Apply first, before other changes or final integrity bindings."""
    if type(source) is not str or sha256(source.encode()).hexdigest() != SOURCE_SHA256:
        raise ValueError("expected the original upgrade job")
    lines = source.splitlines(keepends=True)
    functions = {n.name: n for n in ast.parse(source).body if isinstance(n, ast.FunctionDef)}

    def edit(name, transform):
        node = functions[name]
        old = ''.join(lines[node.lineno-1:node.end_lineno])
        lines[node.lineno-1] = transform(old)
        for i in range(node.lineno, node.end_lineno):
            lines[i] = ''

    def launch(text):
        timer, = [line for line in text.splitlines() if line.startswith(" if timer:args+=")]
        return _LAUNCH + _once(text, timer, " if timer:watch_args241(args)")

    def arm(text):
        start = text.index(" early58('armed')")
        end = text.index(" rec('armed'", start)
        return (text[:start] + " wait_record58('watch-ready',EARLY58['armed'])\n"
                " due=alarm_due58()\n early58('armed')\n" + text[end:])

    def perform(text):
        # The primary still takes a nonblocking exclusive lock. Only the
        # recovery path waits for the bounded primary and rechecks released.
        before, after = text.split(" if action=='answer':")
        before = _once(before, "fcntl.LOCK_EX|fcntl.LOCK_NB", "fcntl.LOCK_EX")
        return (before + " if action=='watchpost':return watchpost241()\n"
                " if action=='answer':" + after)

    edit("owned_timer6", lambda _: "def owned_timer6(name):\n    assert name!=watch+'.timer'\n    return False\n")
    edit("launch53", launch)
    edit("alarm_due58", lambda _: _CLOCK)
    edit("rescue58", lambda _: "")
    edit("arm58", arm)
    edit("watchdog", lambda text: "def watchdog():\n" + text[text.index(" assert have('verifier-ready')"):])
    edit("perform", perform)
    result = ''.join(lines)
    compile(result, "<clock241>", "exec", dont_inherit=True, optimize=0)
    return result
