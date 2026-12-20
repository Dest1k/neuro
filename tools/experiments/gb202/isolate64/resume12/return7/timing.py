"""One TCG-only intervention. Bound the operator fault, time the actual deletion
and client delivery, and suspend the clock path until after independent opening."""
from pathlib import Path


def replace(path, changes):
    p = Path("boundlab") / path
    data = p.read_text()
    for old, new in changes:
        if data.count(old) != 1:
            raise SystemExit("unexpected base " + old)
        data = data.replace(old, new)
    p.write_text(data)


replace("joint.inc", [
    ('        gate("open");', '''        gate("open");
        long long command=r7_now();
        gate("confirm");'''),
    ('        close(proof7[1]);close(listener);', r'''        printf("REOPEN command=%lld confirmed=%lld response=%lld\n",command,absence,response);
        close(proof7[1]);close(listener);'''),
    ('        CHECK(reason==(frozen_owner?R7_EXPIRED:R7_LOST)&&now>=last&&now-t<177*NS);',
     r'''        CHECK(reason==(frozen_owner?R7_EXPIRED:R7_LOST)&&now>=last&&now-t<177*NS);
        /* Only the fault harness can release this pause. Never waits for access. */
        int wake=r7_absolute(now+1200000000LL);
        struct pollfd resume={wake,POLLIN,0};
        CHECK(wake>=0&&poll(&resume,1,1600)==1&&resume.revents==POLLIN&&getppid()>1);
        CHECK(!kill(getppid(),SIGCONT));''')
])
replace("supervisor.c", [
    ('        fault(clk,"/qchronyd");', r'''        long long t_kill=r7_now();
        fault(clk,"/qchronyd");
        printf("FAULT bracket_start=%lld bracket_end=%lld\n",t_kill,r7_now());'''),
    ('    fault(ctl,"/controller");', r'''    fault(ctl,"/controller");
    printf("PAUSE clock_stop=%lld\n",r7_now());
    CHECK(!raise(SIGSTOP));
    printf("RESUME clock_cont=%lld\n",r7_now());'''),
])
