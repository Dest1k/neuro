"""Independent recovery for a private checkout. No production service control."""
from pathlib import Path
import hashlib
import json
import os
import re
import socket
import stat
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from alarm import boot, now, require, supervise


def digest(path):
    m = path.lstat()
    require(stat.S_ISREG(m.st_mode) and m.st_nlink == 1 and m.st_uid == os.geteuid())
    return hashlib.sha256(path.read_bytes()).hexdigest()


def replace(file, raw):
    tmp = file.with_name(file.name + '.' + str(os.getpid()))
    with tmp.open('xb') as f:
        f.write(raw)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, file)


def encode(plan):
    return f"scheduled_maintenance {boot()} {plan.start_ns} {plan.lease_end_ns}\n".encode()


def record(path, **facts):
    replace(path, json.dumps(facts, sort_keys=True).encode())


def bind(folder):
    require(folder.resolve() == folder and folder.parent == HERE)
    require(re.fullmatch(r'lab-[a-z0-9]+', folder.name))
    require(folder.stat().st_uid == os.geteuid() and folder.stat().st_mode & 0o077 == 0)
    cfg = json.loads((folder/'identity').read_bytes())
    require(cfg['operation'] == folder.name and cfg['boot'] == boot())
    require(digest(HERE/'proxy.C') == cfg['base'] and digest(HERE/'proxy.next') == cfg['candidate'])
    require(cfg['base'] != cfg['candidate'])
    return cfg


def verify(folder, plan, revision):
    since = now()
    require((folder/'notice').read_bytes() == encode(plan) + b"Scheduled maintenance\n")
    require((folder/'marker').read_bytes() == encode(plan))
    proof = json.loads((folder/'coverage').read_bytes())
    require(proof == dict(operation=plan.operation, generation=plan.generation,
                          revision=revision, end=plan.deadline_ns,
                          lease=plan.lease_end_ns, isolation=plan.deadline_ns))
    require(since <= now() < plan.deadline_ns-plan.reserve_ns)


def restore(folder, reason, revision, due):
    # ExecStopPost is serialized after main. Never reissue a completed action.
    started = now()
    cfg = bind(folder)
    copy = folder/'gateway.py'
    done = folder/'returned'
    if done.exists():
        require(digest(copy) == cfg['base'] and not (folder/'marker').exists())
        return
    original = digest(copy)
    require(original in (cfg['base'], cfg['candidate']))
    if original != cfg['base']:
        replace(copy, (HERE/'proxy.C').read_bytes())
    require(digest(copy) == cfg['base'])
    compile(copy.read_bytes(), '<recovered>', 'exec', dont_inherit=True)
    ready = now()
    for path in ('marker','notice','coverage'):
        (folder/path).unlink(missing_ok=True)
    record(done, started=started, ready=ready, opened=now(), reason=reason,
           changed=original != cfg['base'], revision=revision, due=due,
           restored=digest(copy), boot=boot(), operation=cfg['operation'])


def main():
    os.umask(0o077)
    folder = HERE/sys.argv[1]
    cfg = bind(folder)
    if sys.argv[2] == 'fallback':
        restore(folder, 'post', -1, 0)
        record(folder/'post', checked=now())
        return
    require(sys.argv[2] == 'guard' and digest(folder/'gateway.py') == cfg['base'])
    with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as server:
        server.bind(str(folder/'guard.sock'))
        server.listen(1)
        server.settimeout(4)
        control, _ = server.accept()
        with control:
            supervise(control, cfg['owner'], folder.name, cfg['limit'],
                      lambda p, r: verify(folder, p, r),
                      lambda *args: restore(folder, *args))


if __name__ == '__main__':
    main()
