"""Generate two new TCG-only faults. The release observation runs after decide()."""
from pathlib import Path
import sys


def change(data, old, new):
    if data.count(old) != 1:
        raise SystemExit("unexpected base " + old)
    return data.replace(old, new)


if __name__ == "__main__":
    if sys.argv[1:] not in (["drop"], ["expiry"]):
        raise SystemExit("expected drop or expiry")
    base = Path("boundlab")
    sup = base / "supervisor.c"
    adapter = base / "joint.inc"
    source = sup.read_text()
    hooks = adapter.read_text()
    timed_out = int(sys.argv[1] == "expiry")
    source = change(source, '    int stall=!!strstr(line," case=stall ");',
                    f'    int stall={timed_out};')
    source = change(source, 'CHECK(!stall&&!boot&&loss+stop+missing_ack==1);',
                    'CHECK(!boot&&!loss&&stop&&!missing_ack);')
    source = change(source, '    confirm7();', '''    CHECK(!kill(manager,SIGKILL));
    CHECK(waitpid(manager,&status,0)==manager&&WIFSIGNALED(status)&&WTERMSIG(status)==SIGKILL);
    CHECK(waitpid(alarm_child,&status,0)==alarm_child&&status==0);''')
    source = change(source, '    w.begin=ns(CLOCK_BOOTTIME);', '''    /* Reap if exited. No wait and no receipt as a prerequisite to restoring the rate.
       An unaccounted live process still prevents the guarded mutation. */
    int access_status=0;
    pid_t collected=waitpid(opening,&access_status,WNOHANG);
    CHECK(collected>=0);
    printf("DETACHED reaped=%d access_result_read=0\\n",collected==opening);
    w.begin=ns(CLOCK_BOOTTIME);''')
    source = change(source, '    sync_is("after",0);', '''    /* First read of the outcome, after the independent decision and any audit. */
    printf("DETACHED decision=%lld inspect=%lld\\n",w.decision,r7_now());
    CHECK(collected==opening&&WIFEXITED(access_status)&&WEXITSTATUS(access_status)==75);
    confirm7();
    sync_is("after",0);''')
    hooks = change(hooks, '        gate("open");', '''        /* The guest deliberately drops the result just after the kernel deletion. */
        gate("forget");
        _exit(75);''')
    i = hooks.index('        long long verified=')
    j = hooks.index('    alarm_child=fork()', i)
    hooks = hooks[:i] + '    }\n' + hooks[j:]
    hooks = change(hooks,'        gate("forget");',r'''        printf("NO_RECEIPT reason=%d last=%lld revoke=%lld\n",reason,last,now);
        gate("forget");''')
    i = hooks.index("    int s;", hooks.index("static void confirm7("))
    j = hooks.index('    gate("late");', i)
    hooks = hooks[:i] + '''    gate("confirm");
''' + hooks[j:]
    adapter.write_text(hooks)
    sup.write_text(source)
    gate = Path("resume12/return7/gate.sh")
    text = change(gate.read_text(), ' open)', ' open|forget)')
    text = change(text,'  nft delete table ip handle "$h"', '''  nft delete table ip handle "$h"
  if [ "$1" = forget ];then exit 0;fi
  ;;
 confirm)
  [ -d /run/r7.revoked ] || exit 91''')
    gate.write_text(text)
