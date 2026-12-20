#include "fixture.h"
extern int fence(void);
static int timer;
static _Noreturn void finish(int rc){
    printf("QUAL3_END rc=%d\n",rc);
    reboot(RB_POWER_OFF);
    _exit(121);
}
#define CHECK(v) do { if(!(v)){printf("FAIL %s:%d errno=%d %s\n",__FILE__,__LINE__,errno,#v);finish(2);} } while(0)
static void continuous(void){
    uint64_t count;
    CHECK(read(timer,&count,sizeof count)<0&&errno==EAGAIN);
}
#include "trace.inc"
static void step(const char *action){
    pid_t p=fork();CHECK(p>=0);
    if(!p){execl("/bin/busybox","busybox","sh","/guest-check",action,NULL);_exit(125);}
    int s;CHECK(waitpid(p,&s,0)==p&&s==0);
    continuous();
}
static void sync_is(const char *stage,int expected){
    int f[2];CHECK(!pipe(f));
    pid_t p=fork();CHECK(p>=0);
    if(!p){
        close(f[0]);if(dup2(f[1],1)!=1)_exit(126);
        close(f[1]);execl("/bin/busybox","busybox","sh","/read-sync",NULL);_exit(125);
    }
    close(f[1]);int s;char b[32]={0};
    CHECK(waitpid(p,&s,0)==p&&s==0);
    CHECK(read(f[0],b,sizeof b-1)>0&&!close(f[0]));
    printf("SYNC %s %s",stage,b);
    CHECK(!strcmp(b,expected?"b true\n":"b false\n"));
    continuous();
}
static int exact_pid(const char *exe,const char *group){
    DIR *d=opendir("/proc");CHECK(d);
    int pid=0;
    for(;;){
        struct dirent *e=readdir(d);if(!e)break;
        int n=atoi(e->d_name);if(n<=1)continue;
        char path[80],b[1024];
        snprintf(path,sizeof path,"/proc/%d/exe",n);if(!linkis(path,exe))continue;
        snprintf(path,sizeof path,"/proc/%d/cgroup",n);
        CHECK(readbuf(path,b,sizeof b)&&!strcmp(group,b));
        CHECK(!pid);pid=n;
    }
    CHECK(!closedir(d)&&pid>1);
    return pid;
}
static void fault(int pid,const char *path){
    int fd=syscall(SYS_pidfd_open,pid,0);CHECK(fd>=0);
    char file[80];snprintf(file,sizeof file,"/proc/%d/exe",pid);
    CHECK(linkis(file,path)&&!syscall(SYS_pidfd_send_signal,fd,SIGKILL,NULL,0));
    CHECK(!close(fd));
    long long t=ns(CLOCK_BOOTTIME);
    while(!access(file,F_OK)){usleep(10000);CHECK(ns(CLOCK_BOOTTIME)-t<NS);}
    CHECK(errno==ENOENT);
}
static void slew(void){
    long long t=ns(CLOCK_BOOTTIME),high=0,last=t-NS;
    for(;;){
        continuous();struct timex tx={0};long long now=ns(CLOCK_BOOTTIME);
        int rc=adjtimex(&tx);
        CHECK(rc>=0&&now-t<12*NS);
        if(now-last>NS/2){printf("RATE rc=%d tick=%ld freq=%ld status=0x%x err=%ld\n",rc,tx.tick,tx.freq,tx.status,tx.maxerror);last=now;}
        if(!rc && tx.tick==10020&&!tx.freq&&!tx.status){
            if(!high)high=now;
            if(now-high>NS/2)return;
        }else high=0;
        usleep(10000);
    }
}
int main(void){
    if(getppid()!=1||!isolated())return 99;
    setbuf(stdout,NULL);setbuf(stderr,NULL);
    char line[2048];
    CHECK(readbuf("/proc/cmdline",line,sizeof line));
    int ambiguous=!!strstr(line," case=ack "),bad=!!strstr(line," case=late "),uncertain=!!strstr(line," case=uncertain ");
    int release=!!strstr(line," case=release ");
    CHECK(release+ambiguous+bad+uncertain+!!strstr(line," case=loss ")==1);
    printf("CASE %s\n",release?"release":ambiguous?"ack":bad?"late":uncertain?"uncertain":"loss");
    timer=timerfd_create(CLOCK_REALTIME,TFD_CLOEXEC|TFD_NONBLOCK);
    struct itimerspec expiry={0};expiry.it_value.tv_sec=time(NULL)+3600;
    CHECK(timer>=0&&!timerfd_settime(timer,TFD_TIMER_ABSTIME|TFD_TIMER_CANCEL_ON_SET,&expiry,NULL));
    umask(077);CHECK(!mkdir(ROOT,0700)&&claim(ROOT "before"));
    step("prepare");
    sync_is("baseline",0);
    CHECK(!writer("observe",0));
    CHECK(!writer("baseline",0)&&base_writes==1);
    CHECK(!unlink(ROOT "before")&&claim(ROOT "permit"));
    step("start");slew();
    int ctl=exact_pid("/controller","0::/system.slice/qcontroller.service\n");
    int clk=exact_pid("/qchronyd","0::/system.slice/qclock.service\n");
    CHECK(!access(ROOT "used",F_OK)&&!access(ROOT "manager",F_OK));
    fault(ctl,"/controller");
    puts("LOSS controller=gone");
    fault(clk,"/qchronyd");
    long long dead=ns(CLOCK_BOOTTIME);
    usleep(100000);step("pending");
    step("seal");
    CHECK(!chmod("/qchronyd",0600));
    step("verify");
    sync_is("orphan",1);
    CHECK(claim(ROOT "sealed"));
    if(release){
        /* An unrelated capable process must leave before a first dispatch. */
        pid_t extra=fork();CHECK(extra>=0);
        if(!extra){for(;;)pause();}
        CHECK(!fence()&&!writes&&!consumed&&access(ROOT "spent",F_OK)<0&&errno==ENOENT);
        int s;CHECK(!kill(extra,SIGTERM)&&waitpid(extra,&s,0)==extra&&WIFSIGNALED(s));
        step("verify");
        CHECK(fence());
        puts("CLEAR unrelated_gone=1 spent_before_dispatch=0");
    }
    if(uncertain){
        pid_t unknown=fork();CHECK(unknown>=0);
        if(!unknown){for(;;)pause();}
        int no=writer("restore",0);
        CHECK(no==2&&!writes&&!consumed&&access(ROOT "spent",F_OK)<0&&errno==ENOENT);
        int s;CHECK(!kill(unknown,SIGTERM)&&waitpid(unknown,&s,0)==unknown);
        puts("BLOCK unconfirmed_writer=1 spent=0 effects=0 utc=0 gpu=0");
        finish(0);
    }
    long long began=ns(CLOCK_BOOTTIME);
    int rc=writer(bad?"badread":"restore",ambiguous);
    long long elapsed=ns(CLOCK_BOOTTIME)-began;
    printf("OUTCOME writer_rc=%d elapsed_ns=%lld\n",rc,elapsed);
    CHECK(writes==1);check_spent();
    int expected=(rc==(ambiguous?137:bad?2:0));
    sync_is("after",0);
    long long limit=dead+10*NS;
    while(ns(CLOCK_BOOTTIME)<limit){continuous();usleep(30000);}
    step("verify");
    CHECK(!writer("audit",0)&&writes==1);
    check_spent();sync_is("later",0);continuous();
    printf("FINAL elapsed_after_kill_ns=%lld effects=1 audit_writes=0 cancel=0 old_verified=0 utc=0 gpu=0\n",ns(CLOCK_BOOTTIME)-dead);
    finish(expected?0:2);
}
