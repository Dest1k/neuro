/* Guest only. Keep the existing seccomp trace and inspect the same child. */
#include <poll.h>
#include <sys/signalfd.h>
#include "wire.h"
static struct {
    int frames[2], output[2], alarm, signals, eof, phase, blocked, expired;
    sigset_t old;
    pid_t pid;
    long long channel, begin, first, received, deadline, dispatch, effect;
    long long fourth, inner, delivered, reaped, end, decision, cutoff, read_done;
    int accepted;
} w;

static void arm_until(long long when){
    struct itimerspec ts={0};
    ts.it_value.tv_sec=when/NS;
    ts.it_value.tv_nsec=when%NS;
    CHECK(timerfd_settime(w.alarm,TFD_TIMER_ABSTIME,&ts,NULL)==0);
    w.deadline=when;
}

static void prepare_watch(void){
    sigset_t mask;
    CHECK(!sigemptyset(&mask)&&!sigaddset(&mask,SIGCHLD));
    CHECK(!sigprocmask(SIG_BLOCK,&mask,&w.old));
    w.signals=signalfd(-1,&mask,SFD_CLOEXEC|SFD_NONBLOCK);
    w.alarm=timerfd_create(CLOCK_BOOTTIME,TFD_CLOEXEC|TFD_NONBLOCK);
    CHECK(w.signals>=0&&w.alarm>=0&&!pipe2(w.frames,O_NONBLOCK|O_CLOEXEC));
    CHECK(!pipe2(w.output,O_NONBLOCK|O_CLOEXEC));
    CHECK(fcntl(w.output[0],F_GETPIPE_SZ)>=4096&&w.output[1]<EVENT_FD);
    struct stat s;
    CHECK(!fstat(w.frames[0],&s)&&S_ISFIFO(s.st_mode));
    w.channel=s.st_ino;
    /* Finite startup guard until the real acquisition stamp arrives. */
    arm_until(w.begin+FRESH_NS);
}

static void redirect_child(void){
    if(dup2(w.frames[1],EVENT_FD)!=EVENT_FD||dup2(w.output[1],1)!=1)_exit(93);
}

static bool ingest(void){
    while(!w.eof){
        struct receipt a;
        ssize_t n=read(w.frames[0],&a,sizeof a);
        if(n<0&&errno==EAGAIN)break;
        if(!n){w.eof=1;break;}
        long long now=ns(CLOCK_BOOTTIME);
        if(n!=sizeof a||a.channel!=w.channel||a.child!=w.pid||a.phase!=w.phase+1)return false;
        if(!w.phase){
            if(w.dispatch||a.first<w.begin||a.first>now||a.inner||a.fourth||a.wall_c||a.wall_d||
               now>=w.deadline)return false;
            w.first=a.first;
            w.received=now;
            arm_until(w.first+FRESH_NS);
        }else if(w.phase==1){
            if(!w.effect||a.first!=w.first||a.fourth<=w.effect||a.inner<a.fourth||
               a.inner>now||a.inner>=w.deadline||a.wall_d<=a.wall_c)return false;
            w.fourth=a.fourth;
            w.inner=a.inner;
            w.delivered=now;
        }else return false;
        w.phase++;
    }
    return true;
}

/* SIGCHLD stays blocked across waitpid/poll. Deadline wins simultaneous events. */
static bool due(long long when){
    if(when<w.deadline)return false;
    w.cutoff=when;
    w.expired=1;
    return true;
}
static bool next_stop(int *status){
    for(;;){
        if(!ingest())return false;
        if(due(ns(CLOCK_BOOTTIME)))return false;
        pid_t got=waitpid(w.pid,status,WNOHANG);
        if(got==w.pid)return true;
        if(got<0)return false;
        struct pollfd f[]={{w.alarm,POLLIN,0},{w.signals,POLLIN,0},
                          {w.eof?-1:w.frames[0],POLLIN,0}};
        int n=poll(f,3,-1);
        if(n<0&&errno==EINTR)continue;
        if(n>0&&f[0].revents==POLLIN&&due(ns(CLOCK_BOOTTIME)))return false;
        if(n<=0||f[0].revents||(f[1].revents&~POLLIN)||
           (f[2].revents&~(POLLIN|POLLHUP)))return false;
        if(f[1].revents&POLLIN){
            struct signalfd_siginfo s;
            ssize_t len=read(w.signals,&s,sizeof s);
            if(len!=sizeof s&&!(len<0&&errno==EAGAIN))return false;
        }
    }
}

static int terminate_child(void){
    w.blocked=1;
    CHECK(kill(w.pid,SIGKILL)==0||errno==ESRCH);
    int status;
    for(;;){
        pid_t got=waitpid(w.pid,&status,0);
        if(got<0&&errno==EINTR)continue;
        CHECK(got==w.pid);
        if(WIFEXITED(status)||WIFSIGNALED(status))break;
        CHECK(WIFSTOPPED(status)); /* no restart of a pending syscall */
    }
    w.reaped=ns(CLOCK_BOOTTIME);
    CHECK(WIFEXITED(status)||WIFSIGNALED(status));
    return WIFSIGNALED(status)?128+WTERMSIG(status):WEXITSTATUS(status);
}

static void decide(int rc){
    int complete=ingest();
    w.read_done=ns(CLOCK_BOOTTIME);
    int valid=complete&&w.eof&&w.phase==2&&rc==0&&!w.blocked&&
              w.received<=w.dispatch&&w.dispatch<=w.effect&&w.effect<w.fourth&&
              w.reaped<=w.end&&w.delivered<=w.read_done&&writes==1;
    continuous();
    if(consumed)check_spent();
    valid=valid&&consumed;
    /* Capture exactly the acceptance boundary. No I/O between timestamp and decision. */
    w.decision=ns(CLOCK_BOOTTIME);
    w.accepted=valid&&w.decision>=w.read_done&&w.decision<w.deadline;
    CHECK(!sigprocmask(SIG_SETMASK,&w.old,NULL));
    CHECK(!close(w.signals)&&!close(w.alarm)&&!close(w.frames[0]));
    char b[4096];
    ssize_t n;
    while((n=read(w.output[0],b,sizeof b))>0)CHECK(fwrite(b,1,n,stdout)==(size_t)n);
    CHECK(!n&&!close(w.output[0]));
    printf("BOUND channel=%lld child=%d frames=%d eof=%d begin=%lld first=%lld received=%lld deadline=%lld\n",
           w.channel,w.pid,w.phase,w.eof,w.begin,w.first,w.received,w.deadline);
    printf("EVENT dispatch=%lld effect_exit=%lld fourth=%lld inner=%lld delivered=%lld\n",
           w.dispatch,w.effect,w.fourth,w.inner,w.delivered);
    printf("OUTCOME writer_rc=%d reaped=%lld end=%lld full_ns=%lld blocked=%d expired=%d\n",
           rc,w.reaped,w.end,w.end-w.begin,w.blocked,w.expired);
    printf("GUARD cutoff=%lld read_done=%lld spent=%d exact_args=%d syscall_exit=%d\n",
           w.cutoff,w.read_done,!!consumed,!!w.dispatch,!!w.effect);
    printf("EXTERNAL decision=%lld age_ns=%lld margin_ns=%lld accepted=%d effects_seen=%d\n",
           w.decision,w.decision-w.first,w.deadline-w.decision,w.accepted,!!w.effect);
}
