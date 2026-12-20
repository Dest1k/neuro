"""Finite TCG experiment. Interpose one independent check on the synthetic source."""
from hashlib import sha256
from pathlib import Path


def checked(name, digest):
    path = Path("boundlab") / name
    if path.resolve() != Path.cwd() / path or sha256(path.read_bytes()).hexdigest() != digest:
        raise SystemExit("unexpected base " + name)
    return path, path.read_text()


client, c = checked("controller.c", "9a4f198124635210d56e321d8bdf261712065b1e996cd0015f57e259d4ef019d")
runner, r = checked("run.sh", "c039bfbba9b207bef64484bb29582eddc3bc5c08de1f264d40918ba0376e05a4")
supervisor, s = checked("supervisor.c", "f6bbca7d52bba809bf2179cb16a0e0268068272590678eb9205d6e21347a41bd")
r = r.replace("loss|expiry|boot)", "silent|invalid)")
c = c.replace('"/run/chrony/iso.sock"', 'ROOT "feed"')
c = c.replace('        execl("/qchronyd"', r'''        int fd=socket(AF_UNIX,SOCK_DGRAM|SOCK_CLOEXEC,0);
        struct sockaddr_un auth={.sun_family=AF_UNIX,.sun_path=ROOT "feed"};
        NEED(fd>=0&&sendto(fd,"A",1,0,(void *)&auth,sizeof auth)==1&&!close(fd));
        long long start=ns(CLOCK_BOOTTIME);
        while(access(ROOT "armed",F_OK)){
            NEED(errno==ENOENT&&ns(CLOCK_BOOTTIME)-start<500000000);
            usleep(5000);
        }
        NEED(!renameat2(AT_FDCWD,ROOT "armed",AT_FDCWD,ROOT "consumed",RENAME_NOREPLACE));
        execl("/qchronyd"''')
c = c.replace('        if(sendto(fd,&x', '''        if(!access(ROOT "silent",F_OK)){usleep(20000);continue;}
        if(!access(ROOT "invalid",F_OK))x.offset=30.25;
        if(sendto(fd,&x''')
i = s.index("/* Finite test lease")
j = s.index("int main(void)", i)
s = s[:i] + r"""
struct packet { struct timeval tv;double offset;int pulse,leap,pad,magic; };
static int receive(int fd,struct packet *p,int *pid){
    char control[CMSG_SPACE(sizeof(struct ucred))];
    struct iovec v={.iov_base=p,.iov_len=sizeof *p};
    struct msghdr m={.msg_iov=&v,.msg_iovlen=1,.msg_control=control,.msg_controllen=sizeof control};
    int n=recvmsg(fd,&m,MSG_DONTWAIT);
    if(n<=0||m.msg_flags&(MSG_TRUNC|MSG_CTRUNC))return -1;
    struct cmsghdr *h=CMSG_FIRSTHDR(&m);
    if(!h||h->cmsg_level!=SOL_SOCKET||h->cmsg_type!=SCM_CREDENTIALS||
        h->cmsg_len!=CMSG_LEN(sizeof(struct ucred)))return -1;
    struct ucred u;memcpy(&u,CMSG_DATA(h),sizeof u);
    if(u.uid||u.pid<=1)return -1;
    *pid=u.pid;return n;
}
static int match(int pid,const char *role){
    char path[80],group[256];snprintf(path,sizeof path,"/proc/%d/exe",pid);
    if(!linkis(path,"/controller"))return 0;
    snprintf(path,sizeof path,"/proc/%d/cgroup",pid);
    return readbuf(path,group,sizeof group)&&!strcmp(group,role);
}
static pid_t prepare_guard(void){
    int fd=socket(AF_UNIX,SOCK_DGRAM|SOCK_CLOEXEC|SOCK_NONBLOCK,0),one=1;
    struct sockaddr_un ep={.sun_family=AF_UNIX,.sun_path=ROOT "feed"};
    CHECK(fd>=0&&!setsockopt(fd,SOL_SOCKET,SO_PASSCRED,&one,sizeof one)&&!bind(fd,(void *)&ep,sizeof ep));
    pid_t g=fork();CHECK(g>=0);
    if(g){CHECK(!close(fd));return g;}
    struct pollfd f={fd,POLLIN,0};struct packet p={0};
    int ctl=0,client=0;
    CHECK(poll(&f,1,4000)==1&&receive(fd,&p,&client)==1&&*(char *)&p=='A');
    int owner=syscall(SYS_pidfd_open,client,0);
    CHECK(owner>=0&&match(client,"0::/system.slice/qclock.service\n"));
    int t=timerfd_create(CLOCK_BOOTTIME,TFD_CLOEXEC|TFD_NONBLOCK);
    struct itimerspec expiry={0};expiry.it_value.tv_nsec=700000000;
    CHECK(t>=0&&!timerfd_settime(t,0,&expiry,NULL));
    long long begin=ns(CLOCK_BOOTTIME),last=begin,raw=ns(CLOCK_MONOTONIC_RAW);
    puts("PREARM pinned=1 lease_ms=700");
    CHECK(claim(ROOT "armed"));
    struct pollfd ev[2]={{t,POLLIN,0},{fd,POLLIN,0}};
    struct sockaddr_un to={.sun_family=AF_UNIX,.sun_path="/run/chrony/iso.sock"};
    int seen=0,bad=0;
    for(;;){
        int n=poll(ev,2,900);
        long long now=ns(CLOCK_BOOTTIME);
        if(n!=1||ev[0].revents||ev[1].revents!=POLLIN||now-last>=700000000||now-begin>15*NS)break;
        int sender=0;
        if(receive(fd,&p,&sender)!=sizeof(p)||!match(sender,"0::/system.slice/qcontroller.service\n")||
            (ctl&&ctl!=sender))break;
        ctl=sender;
        long long age=ns(CLOCK_REALTIME)-p.tv.tv_sec*NS-p.tv.tv_usec*1000;
        if(age<0||age>=50000000||p.pulse||p.pad||p.leap||p.magic!=0x534f434b||
           !(p.offset>0.128&&p.offset<=29.872)){
            bad=1;break;
        }
        if(sendto(fd,&p,sizeof p,0,(void *)&to,sizeof to)!=sizeof p){
            if(!seen&&(errno==ENOENT||errno==ECONNREFUSED))continue;
            break;
        }
        ++seen;
        long long done=ns(CLOCK_BOOTTIME);
        if(done-last>=700000000||done-now>50000000)break;
        struct itimerspec next={0};
        next.it_value.tv_sec=(now+700000000)/NS;next.it_value.tv_nsec=(now+700000000)%NS;
        if(timerfd_settime(t,TFD_TIMER_ABSTIME,&next,NULL))break;
        last=now;raw=ns(CLOCK_MONOTONIC_RAW);
    }
    long long start=ns(CLOCK_BOOTTIME);
    CHECK(!syscall(SYS_pidfd_send_signal,owner,SIGTERM,NULL,0));
    struct pollfd gone={owner,POLLIN,0};
    CHECK(poll(&gone,1,450)==1&&gone.revents&POLLIN);
    long long end=ns(CLOCK_BOOTTIME),rd=ns(CLOCK_MONOTONIC_RAW)-raw;
    struct timex tx={0};int rc=adjtimex(&tx);
    printf("PROTECT seen=%d rejected=%d stale=%d start=%lld end=%lld raw=%lld tick=%ld freq=%ld state=%d\n",
           seen,bad,start-last>=700000000,start-last,end-last,rd,tx.tick,tx.freq,rc);
    CHECK(seen>=10&&match(ctl,"0::/system.slice/qcontroller.service\n"));
    CHECK(start>last&&end>start&&end-last<1300000000&&rd>0&&rd<1300000000);
    CHECK(bad==!access(ROOT "invalid",F_OK));
    CHECK(bad?start-last<700000000:start-last>=700000000);
    CHECK(rc==TIME_ERROR&&tx.tick==10000&&!tx.freq&&tx.status==STA_UNSYNC&&tx.maxerror==16000000);
    _exit(0);
}
""" + s[j:]
s = s.replace('case=loss ', 'case=silent ').replace('case=expiry ', 'case=invalid ')
s = s.replace('    CHECK(!unlink(ROOT "before")', '    pid_t g=prepare_guard();\n    CHECK(!unlink(ROOT "before")')
s = s.replace("    loss_test(ctl,clk,stop);", r'''    CHECK(clk>1&&!access(ROOT "consumed",F_OK));
    CHECK(claim(stop?ROOT "invalid":ROOT "silent"));
    int status;
    CHECK(waitpid(g,&status,0)==g&&status==0);
    CHECK(ctl==exact_pid("/controller","0::/system.slice/qcontroller.service\n"));
    puts("WITNESS source_process=alive");
    fault(ctl,"/controller");''')
for path, source in ((client, c), (supervisor, s), (runner, r)):
    path.write_text(source)
