"""Generate only a disposable copy of the isolated 1246 guest. No host operations."""
import hashlib
from pathlib import Path
import sys


def load(name, sha):
    p = Path("boundlab") / name
    if p.resolve() != Path.cwd() / p or hashlib.sha256(p.read_bytes()).hexdigest() != sha:
        raise ValueError(name)
    return p.read_text()


def once(data, key, new):
    if data.count(key) != 1:
        raise ValueError(key)
    return data.replace(key, new)


def build():
    code = load("supervisor.c", "100334393f653c2e027a14d9d946e71a8f61ca4e3d339a26114ad3b7f716a19e")
    shell = load("guest-check", "ae2ae3e35799be00d05854766815bc5fa04e8a21ea0d42de9aa34a7ce957ec4d")
    hooks = load("joint.inc", "28b25dd0e3cf0c8819f8c7e0ed92028ebcae0c3c699fc96f7afc3bf4ec9b87fc")
    load("run.sh", "e10bbfb540b476d36417ef0b33b1c6df70f3a30723dba180252f09f1726cde42")
    # Keep both daemons running, verify the same PIDs across reloading their masks.
    code = once(code, '    observe_rate("active",6*NS);', r'''    long long arming=r7_now();
    step("preseal");
    CHECK(ctl==exact_pid("/controller","0::/system.slice/qcontroller.service\n"));
    CHECK(clk==exact_pid("/qchronyd","0::/system.slice/qclock.service\n"));
    printf("PREPARE mask_begin=%lld mask_end=%lld same=1\n",arming,r7_now());
    observe_rate("active",6*NS);''')
    code = once(code, '    step("seal");', r'''    long long begin_stop=r7_now();
    step("seal");
    long long end_stop=r7_now();''')
    code = once(code, '    sync_is("orphan",0);', r'''    long long end_check=r7_now();
    sync_is("orphan",0);
    printf("CHECKS begin=%lld stopped=%lld checked=%lld done=%lld\n",
           begin_stop,end_stop,end_check,r7_now());''')
    code = once(code, '    confirm7();', '    confirm7();\n    step("refuse");')
    # The independent lease alarm itself releases the injected pause.
    a = hooks.index('        /* Only the fault harness')
    z = hooks.index('        _exit(0);', a)
    hooks = hooks[:a] + '''        CHECK(getppid()>1&&!kill(getppid(),SIGCONT));
''' + hooks[z:]
    a = shell.index(" seal)\n")
    z = shell.index(" verify)\n", a)
    old = shell[a:z]
    masks = old[old.index('  for s in qcontroller qclock;do ln'):old.index('  for s in qclock qcontroller; do')]
    refuse = old[old.index('  for s in qclock qcontroller; do'):]
    shell = shell[:a] + " preseal)\n" + masks + r'''  for s in qclock qcontroller; do
    [ "$(ctl show "$s.service" -p LoadState --value)" = masked ]
    [ "$(ctl show "$s.service" -p ActiveState --value)" = active ]
  done
  ;;
 seal)
  ctl stop qcontroller.service qclock.service
  ctl reset-failed qcontroller.service qclock.service
  ;;
 refuse)
''' + refuse + r''' verify)
  rows=$(ctl show --all -p Id -p LoadState -p ActiveState -p MainPID -p Job -p NRestarts \
    qclock.service qcontroller.service systemd-timesyncd.service dbus-org.freedesktop.timesync1.service chrony.service chronyd.service)
  echo "$rows" | /bin/busybox awk '
    /^Id=/ { if ($0 !~ /^Id=(qclock|qcontroller|systemd-timesyncd|dbus-org[.]freedesktop[.]timesync1|chrony|chronyd)[.]service$/ || ids[$0]++) exit 2; n++;next }
    /^(LoadState=masked|ActiveState=inactive|MainPID=0|Job=|NRestarts=0)$/ { k[$0]++;next }
    /^$/ {next}
    {exit 3}
    END { if(n!=6||k["LoadState=masked"]!=6||k["ActiveState=inactive"]!=6||k["MainPID=0"]!=6||k["Job="]!=6||k["NRestarts=0"]!=6)exit 4 }
  ' || { echo "$rows";exit 95; }
''' + shell[shell.index('  jobs=$(ctl list-jobs',z):]
    for name, new in (("supervisor.c", code), ("guest-check", shell), ("joint.inc", hooks)):
        (Path("boundlab") / name).write_text(new)


if __name__ == "__main__":
    if len(sys.argv) != 1:
        raise SystemExit("unexpected argument")
    build()
