"""Negative-only fixture. Keep a pending guest operation stopped across expiry."""
from pathlib import Path
import runpy

base = runpy.run_path(str(Path(__file__).with_name("preseal.py")))
load, once = base["load"], base["once"]
s = load("supervisor.c", "fddf302f999e317aec15851e0d18cd19123bfbf30c05e651227c9e3471ccc7fb")
t = load("trace.inc", "a1a4c7cbf0b86b5040f0dda1a038f557921481d537e9f447040f76772a01bf83")
s = once(s, '#include "trace.inc"', '''static int stamps11[2];
static long long source11, old11, stopped11;
#include "trace.inc"''')
s = once(s, "lease_ms=700", "initial_ms=700 renew_ms=250")
s = once(s, "    pid_t g=prepare_guard();", '''    CHECK(!pipe2(stamps11,O_NONBLOCK|O_CLOEXEC));
    pid_t g=prepare_guard();
    CHECK(!close(stamps11[1]));''')
s = once(s, '    CHECK(seen>=10&&end>start&&end-last<1300000000);',
         '''    CHECK(seen>=10&&end>start&&end-last<1300000000);
    CHECK(write(stamps11[1],&last,sizeof last)==sizeof last);''')
s = once(s, '    long long dead=ns(CLOCK_BOOTTIME);', '''    long long dead=ns(CLOCK_BOOTTIME);
    char extra;
    CHECK(read(stamps11[0],&source11,sizeof source11)==sizeof source11);
    CHECK(source11>0&&source11<dead&&!read(stamps11[0],&extra,1)&&!close(stamps11[0]));''')
# Never dispatch. Even a failed timing assertion cannot resume this syscall.
i = t.index("        w.dispatch=ns(CLOCK_BOOTTIME);")
j = t.index("    }\n    continuous();", i)
t = t[:i] + r'''        old11=ns(CLOCK_BOOTTIME);
        if(due(old11)||old11>=source11+FRESH_NS)return terminate_child();
        long long target=source11+FRESH_NS+20000000;
        struct timespec when={target/NS,target%NS};
        CHECK(!clock_nanosleep(CLOCK_BOOTTIME,TIMER_ABSTIME,&when,NULL));
        stopped11=ns(CLOCK_BOOTTIME);
        return terminate_child();
''' + t[j:]
i = s.index("    if(!w.effect){")
j = s.index("    /* First read of the outcome", i)
s = s[:i] + r'''    printf("REFUSE source=%lld checked=%lld expiry=%lld stopped=%lld local=%lld\n",
           source11,old11,source11+FRESH_NS,stopped11,w.deadline);
    CHECK(w.phase==1&&w.eof&&w.n==9&&consumed&&rc==137&&w.blocked&&!w.accepted);
    CHECK(!w.effect&&!writes&&!w.dispatch&&w.reaped>0);
    CHECK(old11>=w.begin&&old11<source11+FRESH_NS&&source11+FRESH_NS<=stopped11);
    CHECK(stopped11<w.deadline&&stopped11<=w.reaped);
    struct timex after={0};
    CHECK(adjtimex(&after)==TIME_ERROR&&after.tick==10200&&after.freq==-1966080);
    printf("RESIDUAL tick=%ld freq=%ld no_dispatch=1 retry=0\n",after.tick,after.freq);
''' + s[j:]
i = s.index("    long long limit=dead+10*NS;")
s = s[:i] + r'''    step("verify");check_spent();continuous();
    puts("DELAY_END spent=1 writes=0 rate_restored=0 utc=0 gpu=0");
    finish(0);
}
'''
# No handover to another clock in this deliberately unrecovered TCG fixture.
s = once(s, "static void handover(", "static __attribute__((unused)) void handover(")
Path("boundlab/trace.inc").write_text(t)
Path("boundlab/supervisor.c").write_text(s)
