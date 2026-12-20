"""Inject relay pause in the single-boot TCG fixture. No host service operations."""
from hashlib import sha256
from pathlib import Path


def checked(name, digest):
    path = Path("boundlab") / name
    if path.resolve() != Path.cwd() / path or sha256(path.read_bytes()).hexdigest() != digest:
        raise SystemExit("unexpected base " + name)
    return path, path.read_text()


runner, r = checked("run.sh", "77e04e1e02c769983f7c8c97dd708c15237309068247c5fb2a0c702d2987dffd")
supervisor, s = checked("supervisor.c", "1ac8158c094c6f84be24c9543d1afc4eacc2e072e92ff396c941de3cc24d5759")
r = r.replace("silent|invalid)", "freeze|late)")
s = s.replace("case=silent ", "case=freeze ").replace("case=invalid ", "case=late ")
s = s.replace('claim(stop?ROOT "invalid":ROOT "silent")', 'claim(stop?ROOT "late":ROOT "freeze")')
a = s.index("    long long close=ns(CLOCK_MONOTONIC_RAW);", s.index("static pid_t prepare_guard"))
b = s.index("    long long start=ns(CLOCK_BOOTTIME);", a)
c = s.index("    CHECK(bad==", b)
d = s.index("    CHECK(rc==TIME_ERROR", c)
s = s[:a] + r"""
    long long upper=ns(CLOCK_MONOTONIC_RAW);
    struct beat { long long a,now,b,done; int sender; };
    int bus[2];
    CHECK(!socketpair(AF_UNIX,SOCK_SEQPACKET|SOCK_NONBLOCK|SOCK_CLOEXEC,0,bus));
    pid_t relay=fork();
    CHECK(relay>=0);
    if(!relay){
        if(close(bus[0])||close(t)||close(owner))_exit(35);
        struct sockaddr_un to={.sun_family=AF_UNIX,.sun_path="/run/chrony/iso.sock"};
        int sent=0;
        for(;;){
            if(poll(&f,1,950)!=1||f.revents!=POLLIN)_exit(36);
            long long a=ns(CLOCK_MONOTONIC_RAW),now=ns(CLOCK_BOOTTIME),b=ns(CLOCK_MONOTONIC_RAW);
            int sender=0;
            if(receive(fd,&p,&sender)!=sizeof(p)||!match(sender,"0::/system.slice/qcontroller.service\n")||
               (ctl&&ctl!=sender)||b<a||b-a>=500000||now-last>=700000000||now-begin>15*NS)_exit(37);
            ctl=sender;
            long long stamp=p.tv.tv_sec*NS+p.tv.tv_usec*1000;
            long long age=ns(CLOCK_REALTIME)-stamp;
            if(age<0||age>=50000000||p.pulse||p.pad||p.leap||p.magic!=0x534f434b||
                !(p.offset>0.128&&p.offset<=29.872))_exit(38);
            if(!access(ROOT "freeze",F_OK)){
                printf("RELAY freeze_before_send=1 sent=%d\n",sent);
                raise(SIGSTOP);
                _exit(39);
            }
            if(!access(ROOT "late",F_OK))usleep(95000);
            long long final=ns(CLOCK_BOOTTIME);
            age=ns(CLOCK_REALTIME)-stamp;
            if(final<now||final-now>=50000000||age<0||age>=50000000||final-last>=700000000){
                printf("RELAY refused_before_send=1 sent=%d age_ns=%lld\n",sent,age);
                _exit(40);
            }
            if(sendto(fd,&p,sizeof p,MSG_DONTWAIT,(void *)&to,sizeof to)!=sizeof p){
                if(!sent&&(errno==ENOENT||errno==ECONNREFUSED))continue;
                _exit(41);
            }
            long long done=ns(CLOCK_BOOTTIME);
            struct beat beat={a,now,b,done,sender};
            if(done<now||done-now>=50000000||done-last>=700000000||
               send(bus[1],&beat,sizeof beat,MSG_NOSIGNAL)!=sizeof beat)_exit(42);
            ++sent;last=now;
        }
    }
    int peer=syscall(SYS_pidfd_open,relay,0);
    CHECK(peer>=0&&!close(bus[1])&&!close(fd));
    struct pollfd ev[3]={{t,POLLIN,0},{bus[0],POLLIN,0},{peer,POLLIN,0}};
    int seen=0,bad=0;
    puts("SPLIT timer_owner=independent relay_pinned=1 lease_ms=700");
    CHECK(claim(ROOT "armed"));
    for(;;){
        int n=poll(ev,3,900);
        long long now=ns(CLOCK_BOOTTIME);
        if(n<1||ev[0].revents||now-last>=700000000||now-begin>=15*NS)break;
        if(ev[2].revents||ev[1].revents!=POLLIN){bad=1;break;}
        struct beat beat;
        if(recv(bus[0],&beat,sizeof beat,MSG_TRUNC)!=sizeof beat||beat.a<=upper||
           beat.b<beat.a||beat.b-beat.a>=500000||beat.now<=last||beat.done<beat.now||
           now<beat.done||now-beat.now>=50000000||beat.sender<=1||
           (ctl&&beat.sender!=ctl))break;
        struct itimerspec next={0};
        next.it_value.tv_sec=(beat.now+700000000)/NS;next.it_value.tv_nsec=(beat.now+700000000)%NS;
        if(ns(CLOCK_BOOTTIME)-last>=700000000||timerfd_settime(t,TFD_TIMER_ABSTIME,&next,NULL))break;
        last=beat.now;raw=beat.a;upper=beat.b;ctl=beat.sender;++seen;
    }
    int stopped=0,status=0;
    if(!bad){
        siginfo_t info={0};
        stopped=(!waitid(P_PID,relay,&info,WSTOPPED|WNOWAIT|WNOHANG)&&
                 info.si_code==CLD_STOPPED&&info.si_status==SIGSTOP);
    }
    int killed=syscall(SYS_pidfd_send_signal,peer,SIGKILL,NULL,0);
    int missing=killed<0&&errno==ESRCH;
""" + s[b:c].replace("left-close", "left-upper").replace("close-raw", "upper-raw") + r"""
    CHECK(waitpid(relay,&status,0)==relay);
    printf("INDEPENDENT frozen=%d expired=%d relay_exit=%d relay_signal=%d client_exit=1\n",
           stopped,!!ev[0].revents,WIFEXITED(status)?WEXITSTATUS(status):-1,
           WIFSIGNALED(status)?WTERMSIG(status):0);
    if(!access(ROOT "late",F_OK)){
        CHECK(bad&&(!killed||missing)&&WIFEXITED(status)&&WEXITSTATUS(status)==40&&start-last<700000000);
    }else{
        CHECK(!access(ROOT "freeze",F_OK)&&!bad&&stopped&&!killed&&WIFSIGNALED(status)&&
              WTERMSIG(status)==SIGKILL&&start-last>=700000000&&(ev[0].revents&POLLIN));
    }
""" + s[d:]
runner.write_text(r)
supervisor.write_text(s)
