/* Ephemeral QEMU TCG PID 1 only. No external reference or service. */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/reboot.h>
#include <sys/socket.h>
#include <sys/time.h>
#include <sys/timerfd.h>
#include <sys/timex.h>
#include <sys/un.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>
#define NS 1000000000LL
#ifndef DIRECTION
#define DIRECTION 1
#endif
_Static_assert(DIRECTION==1 || DIRECTION==-1, "direction");
#define CHECK(e) do { if (!(e)) {printf("SUP_REFUSED line=%d errno=%d\n",__LINE__,errno);finish(2);} } while(0)
static _Noreturn void finish(int rc){
    printf("ISOLATE2_END rc=%d\n",rc);
    reboot(RB_POWER_OFF);
    _exit(127);
}
static long long ns(clockid_t clock){
    struct timespec t;
    CHECK(!clock_gettime(clock,&t));
    return t.tv_sec*NS+t.tv_nsec;
}
static int timer;
static void continuous(void){
    unsigned long long v;
    CHECK(read(timer,&v,sizeof v)<0 && errno==EAGAIN);
}
static int run(const char *action){
    pid_t p=fork();
    CHECK(p>=0);
    if(!p){execl("/probe","probe",action,NULL);_exit(127);}
    int s;
    CHECK(waitpid(p,&s,0)==p&&WIFEXITED(s));
    continuous();
    return WEXITSTATUS(s);
}
static long long rate(void){
    struct timex tx={0};
    CHECK(adjtimex(&tx)>=0);
    return (tx.tick-10000LL)*100*65536+tx.freq;
}
int main(int argc,char **argv){
    if(getpid()!=1 || getuid()!=0 || argc!=2 ||
        (strcmp(argv[1],"normal") && strcmp(argv[1],"real"))) return 99;
    setbuf(stdout,NULL);
    int sig=!strcmp(argv[1],"normal")?SIGTERM:SIGKILL;
    timer=timerfd_create(CLOCK_REALTIME,TFD_CLOEXEC|TFD_NONBLOCK);
    struct itimerspec expiry={0};
    expiry.it_value.tv_sec=time(NULL)+3600;
    CHECK(timer>=0&&!timerfd_settime(timer,TFD_TIMER_ABSTIME|TFD_TIMER_CANCEL_ON_SET,&expiry,NULL));
    /* Guarded probe verifies QEMU, TCG, boot markers and absence of other userspace. */
    CHECK(!run("observe"));
    CHECK(!run("baseline"));
    long long initial=rate();
    pid_t p=fork();
    CHECK(p>=0);
    if(!p){execl("/usr/sbin/chronyd","chronyd","-n","-d","-f","/etc/chrony-test.conf","-u","_chrony",NULL);_exit(127);}
    int fd=socket(AF_UNIX,SOCK_DGRAM|SOCK_CLOEXEC|SOCK_NONBLOCK,0);
    CHECK(fd>=0);
    struct sockaddr_un to={.sun_family=AF_UNIX,.sun_path="/run/chrony/iso.sock"};
    long long start=ns(CLOCK_MONOTONIC_RAW),w0=ns(CLOCK_REALTIME),next=0,high_start=0;
    int count=0;
    for(;;){
        continuous();
        long long t=ns(CLOCK_MONOTONIC_RAW);
        CHECK(t-start<35*NS&&waitpid(p,NULL,WNOHANG)==0);
        if(t>=next){
            struct {struct timeval tv;double offset;int pulse,leap,pad,magic;} s={.magic=0x534f434b};
            CHECK(!gettimeofday(&s.tv,NULL));
            s.offset=DIRECTION*0.837+((t-start)-(s.tv.tv_sec*NS+s.tv.tv_usec*1000-w0))/1e9;
            if(sendto(fd,&s,sizeof s,0,(void *)&to,sizeof to)==sizeof s) count++;
            else CHECK(!count && (errno==ENOENT||errno==ECONNREFUSED));
            next=t+200000000;
        }
        long long value=rate();
        if(DIRECTION*value>1500LL*65536){
            if(!high_start) high_start=t;
            if(t-high_start>500000000) break;
        }else high_start=0;
        usleep(10000);
    }
    CHECK(close(fd)==0 && count>0 && !run("observe"));
    printf("SUP_SLEW samples=%d signal=%d\n",count,sig);
    long long began=ns(CLOCK_BOOTTIME);
    CHECK(kill(p,sig)==0);
    int status;
    CHECK(waitpid(p,&status,0)==p);
    if(sig==SIGKILL) CHECK(WIFSIGNALED(status)&&WTERMSIG(status)==sig);
    else CHECK(WIFEXITED(status)&&WEXITSTATUS(status)==0);
    while(waitpid(-1,NULL,0)>0){}
    CHECK(errno==ECHILD);
    continuous();
    long long residual=rate();
    printf("SUP_EXIT residual_scaled=%lld\n",residual);
    if(sig==SIGKILL) CHECK(DIRECTION*residual>1500LL*65536);
    CHECK(!run("restore"));
    long long elapsed=ns(CLOCK_BOOTTIME)-began;
    CHECK(elapsed>0 && elapsed<1300000000LL);
    CHECK(run("restore")==2);
    sleep(2);
    CHECK(!run("verify") && initial==rate());
    continuous();
    printf("SUP_END return_ns=%lld no_cancel=1 second_refused=1 no_sync_claim=1 gpu=0\n",elapsed);
    finish(0);
}
