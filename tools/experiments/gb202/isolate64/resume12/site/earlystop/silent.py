"""Modify an isolated 1254 fixture only. Source stops before fault injection."""
from pathlib import Path
import runpy

base = runpy.run_path(str(Path(__file__).with_name("preseal.py")))
load, once = base["load"], base["once"]
s = load("supervisor.c", "fddf302f999e317aec15851e0d18cd19123bfbf30c05e651227c9e3471ccc7fb")
w = load("writer.c", "dfbcc35053c8802a443395808ce8aaca0a50d63892b326d3f42ae77551f5dd04")
h = load("guest-check", "287b8136088fc5852dc7e75d62d9cda81b2bf392ba9a0a0bd72eb541b1ba031b")
load("lease.h", "0d875fff815b027bda508edf68e5dedb4ebcf60db9ad94ceb619ec105c9b7557")
s = once(s, "lease_ms=700", "initial_ms=700 renew_ms=250")
s = once(s, "if(now-high>NS/2)return;", "if(now>=high)return;")
start = s.index("    /* Fault injection,")
end = s.index("    long long dead=", start)
s = s[:start] + r'''    continuous();
    long long request=r7_now();
    CHECK(claim(ROOT "silent"));
    printf("SILENCE request=%lld manager_running=1\n",request);
    int status;
    CHECK(waitpid(g,&status,0)==g&&status==0);
    CHECK(!poll(&control,1,0)&&claim(ROOT "break"));
    siginfo_t info={0};
    CHECK(!waitid(P_PID,manager,&info,WSTOPPED|WNOWAIT)&&info.si_code==CLD_STOPPED);
''' + s[end:]
s = once(s, '    if(before_fault)finish(2);\n    printf("PINNED first=%d exited=1 signals_from_guard=0\\n",vanished);',
         r'''    CHECK(before_fault&&!vanished);
    printf("PINNED first=%d exited=1 signals_from_guard=1\n",vanished);''')
start = s.index('    if(frozen_owner){\n        CHECK((gone')
end = s.index('    _exit(0);', start)
s = s[:start] + r'''    CHECK(!bad&&!ev[3].revents&&ev[0].revents==POLLIN&&relay_rc==-1);
    CHECK(!access(ROOT "silent",F_OK)&&start>=last+R7_TTL&&start<last+700000000);
    printf("SOURCE sample=%lld due=%lld detect=%lld read=%lld flags=%d maxerr=%ld\n",
           last,last+R7_TTL,start,r7_now(),tx.status,tx.maxerror);
    CHECK(rc==TIME_ERROR&&tx.status==STA_UNSYNC&&tx.maxerror==16000000);
    CHECK(tx.tick==10000&&!tx.freq);
''' + s[end:]
s = once(s, "clean=loss;", "clean=1;")
# Normal service exit must be verified before reset-failed. No redundant stop.
h = once(h, '  ctl stop qclock.service\n  [ "$(ctl show qclock.service -p Result',
         '  [ "$(ctl show qclock.service -p Result')
i = w.index("static void audit(")
j = w.index("int main(", i)
routine = w[i:j].replace("void audit(", "void unspent(").replace("claimed();", "absent(SPENT);")
routine = routine.replace("delay_ms(20);", "delay_ms(1050);").replace("AUDIT", "UNSPENT")
w = w[:i] + routine + w[i:]
w = once(w, "if (pre) baseline(timer);",
         'if (pre) baseline(timer);\n        else if (!strcmp(op,"unspent")) unspent(timer);')
i = s.index("    if(clean){\n        struct timex before")
j = s.index("    if(missing_ack)CHECK(", i)
s = s[:i] + s[j:]
i = s.index("    w.begin=ns(CLOCK_BOOTTIME);")
proof = s[s.index('    CHECK(write(proof7'):s.index('    sync_is("after"')]
s = s[:i] + r'''    long long measured=r7_now();
    int outcome=writer("unspent",0);
    long long verdict=r7_now();
    printf("READBACK start=%lld verdict=%lld rc=%d writes=%u\n",measured,verdict,outcome,writes);
''' + proof + r'''    CHECK(!outcome&&!writes&&access(ROOT "spent",F_OK)&&errno==ENOENT);
    step("verify");sync_is("later",0);continuous();
    CHECK(verdict>measured&&verdict-measured<1300000000&&r7_now()-gate_start<300*NS);
    puts("SILENT_END strict=1 unspent=1 retry=0 utc=0 gpu=0");
    finish(0);
''' + s[i:]
for name, data in [("supervisor.c", s), ("writer.c", w), ("guest-check", h)]:
    Path("boundlab", name).write_text(data)
