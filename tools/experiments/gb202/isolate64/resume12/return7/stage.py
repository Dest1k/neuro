"""Compile one single-use TCG image from checked sources, with no host system changes."""
import hashlib
from pathlib import Path
import sys

def checked(name, digest):
    path = Path("boundlab") / name
    if path.resolve() != Path.cwd() / path or hashlib.sha256(path.read_bytes()).hexdigest() != digest:
        raise SystemExit("unexpected base " + name)
    return path, path.read_text()


def once(data, old, new):
    if data.count(old) != 1:
        raise SystemExit("unexpected template " + old)
    return data.replace(old, new)


if __name__ == "__main__":
    runner, run = checked("run.sh", "07ec7cc53a22c4520dd825cded9473b984f43961a39ee1595f5d995c60204c9a")
    guest, shell = checked("guest-check", "ae2ae3e35799be00d05854766815bc5fa04e8a21ea0d42de9aa34a7ce957ec4d")
    runner.write_text(once(once(run, 'freeze|late)', 'boot|disconnect|overdue|lostack)'),
                           '( cd "$root";find . -type f', 'bash resume12/return7/image.sh "$root"\n( cd "$root";find . -type f'))
    if sys.argv[1:] == ["smoke"]:
        guest.write_text(once(shell, ' boot)', ''' boot)
  for a in prepare apply open late;do /bin/busybox sh /gate "$a";done'''))
        raise SystemExit(0)
    if sys.argv[1:] != ["joint"]:
        raise SystemExit("unknown case")
    base = Path(__file__).resolve().parent
    child, writer = checked("writer.c", "f388d9da237cc4d8e702546918df7a5dea5c333aac5503f11ea86750a20c758e")
    checked("trace.inc", "a1a4c7cbf0b86b5040f0dda1a038f557921481d537e9f447040f76772a01bf83")
    watch, timer = checked("watch.inc", "ddd5c8ff63bcc8aea3d80c794214f05f2af800d817e40519d1f9db2ceedc634d")
    runner, code = checked("supervisor.c", "af3a947aa554073175902c7b333e216b4f4b54399173a347765ba522bb01d471")
    # Keep one immutable earlier bound, including startup, and observe a lost terminal frame.
    watch.write_text(once(timer, "            arm_until(w.first+FRESH_NS);",
                          "            if(w.deadline!=w.begin+FRESH_NS)return false;"))
    child.write_text(once(writer, "        report.phase=2;", '''        if(!access(ROOT "/noack",F_OK))_exit(74);
        report.phase=2;'''))
    for f in ("joint.inc", "lease.h"):
        (Path("boundlab") / f).write_bytes((base / f).read_bytes())
    code = once(code, '#include "trace.inc"', '#include "trace.inc"\n#include "joint.inc"')
    code = once(code, "case=freeze ", "case=disconnect ")
    code = once(code, "case=late ", "case=overdue ")
    code = once(code, '    CHECK(!stall&&loss+stop+boot==1);', '''    missing_ack=!!strstr(line," case=lostack ");
    frozen_owner=stop||missing_ack;
    clean=loss;
    CHECK(!stall&&!boot&&loss+stop+missing_ack==1);''')
    code = once(code, '    pid_t g=prepare_guard();', '''    prearm7();
    struct pollfd control={brake,POLLIN,0};
    CHECK(!poll(&control,1,0));
    pid_t g=prepare_guard();''')
    code = once(code, '    CHECK(claim(ROOT "armed"));', '''    struct pollfd active={brake,POLLIN,0};
    CHECK(!poll(&active,1,0)&&claim(ROOT "armed"));''')
    code = once(code, 'struct pollfd ev[3]={{t,POLLIN,0},{bus[0],POLLIN,0},{peer,POLLIN,0}};',
                'struct pollfd ev[4]={{t,POLLIN,0},{bus[0],POLLIN,0},{peer,POLLIN,0},{brake,POLLIN,0}};')
    code = once(code, 'int n=poll(ev,3,900);','int n=poll(ev,4,900);')
    code = once(code, "if(n<1||ev[0].revents", "if(n<1||ev[3].revents||ev[0].revents")
    a = code.index('        struct itimerspec next={0};')
    b = code.index('        last=beat.now;', a)
    code = code[:a] + '''        struct r7_timer lease={t,last+R7_TTL};
        if(!r7_extend(&lease,beat.now,begin+15*NS))break;
        t=lease.fd;ev[0].fd=t;
''' + code[b:]
    a = code.index('    int stopped=0,status=0;')
    b = code.index('    struct pollfd gone=', a)
    code = code[:a] + '''    int status=0;
    long long start=ns(CLOCK_BOOTTIME);
    int sig=syscall(SYS_pidfd_send_signal,owner,SIGTERM,NULL,0);
    int vanished=sig<0&&errno==ESRCH;
    int killed=syscall(SYS_pidfd_send_signal,peer,SIGKILL,NULL,0);
    int lost=killed<0&&errno==ESRCH;
    CHECK(!sig||vanished);
''' + code[b:]
    a = code.index('    CHECK(seen>=10&&match')
    b = code.index('    _exit(0);', a)
    code = code[:a] + r'''    CHECK(waitpid(relay,&status,0)==relay&&(!killed||lost));
    printf("LIMIT revoked=%d exit=%lld already_gone=%d last_age=%lld\n",
           !!(ev[3].revents&POLLHUP),end,vanished,end-last);
    int relay_rc=WIFEXITED(status)?WEXITSTATUS(status):-1;
    printf("CLIENT loss_before_timer=%d relay_rc=%d\n",bad,relay_rc);
    CHECK(seen>=10&&end>start&&end-last<1300000000);
    if(frozen_owner){
        CHECK(vanished&&((bad&&relay_rc==41)||(!bad&&(ev[3].revents&POLLHUP))));
    }else CHECK(!bad&&(ev[3].revents&POLLHUP));
    CHECK(rc==TIME_ERROR&&tx.status==STA_UNSYNC&&tx.maxerror==16000000);
    CHECK(frozen_owner?(tx.tick==10200&&tx.freq==-1966080):(tx.tick==10000&&!tx.freq));
''' + code[b:]
    a = code.index('    CHECK(claim(stop?ROOT')
    b = code.index('    step("seal");', a)
    code = code[:a] + r'''    long long request=r7_now();
    CHECK(claim(ROOT "break"));
    if(frozen_owner){
        siginfo_t info={0};
        CHECK(!waitid(P_PID,manager,&info,WSTOPPED|WNOWAIT)&&info.si_code==CLD_STOPPED);
        fault(clk,"/qchronyd");
        puts("FAULT controller_stopped=1 regulator_killed=1");
    }
    int status;
    CHECK(waitpid(g,&status,0)==g&&status==0);
    long long dead=ns(CLOCK_BOOTTIME);
    printf("BRAKED from_request_ns=%lld\n",dead-request);
    CHECK(ctl==exact_pid("/controller","0::/system.slice/qcontroller.service\n"));
    fault(ctl,"/controller");
    if(clean)step("clean");
    else CHECK(!unlink("/run/temporary.conf"));
''' + code[b:]
    code = once(code, '    CHECK(!chmod("/qchronyd",0600));', '''    CHECK(!chmod("/qchronyd",0600));
    CHECK(poll(&control,1,1000)==1&&(control.revents&POLLHUP));
    confirm7();''')
    code = once(code, '    w.begin=ns(CLOCK_BOOTTIME);', '''    if(missing_ack)CHECK(claim(ROOT "noack"));
    w.begin=ns(CLOCK_BOOTTIME);''')
    code = once(code, '    if(expected&&w.accepted&&!stall)handover();', r'''    if(missing_ack)expected=!w.accepted&&rc==74&&w.phase==1&&w.eof&&w.effect&&writes==1;
    printf("JOINT accepted=%d ack_lost=%d return_ns=%lld full_ns=%lld\n",
           w.accepted,missing_ack,w.decision-w.begin,r7_now()-gate_start);
    CHECK(r7_now()-gate_start<300*NS);
    if(boot)handover();''')
    runner.write_text(code)
    # Choose the span before running. Never search for or discard a favorable endpoint.
    code = once(code, '    observe_rate("active",2*NS);', '    observe_rate("active",6*NS);')
    code = once(code, '    CHECK(dm*1000000<=(b.a-a.close)*1020000);', '''    CHECK(dm*1000000<=(b.a-a.close)*1020000);
    CHECK((__int128)dm*100000000000LL<=(__int128)(b.a-a.close)*102*999999497LL);''')
    runner.write_text(code)
