/* Local timerfd test. Uses only this process's descriptors and its own child. */
#define _GNU_SOURCE
#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <signal.h>
#include <sys/wait.h>
#include <stdint.h>
#include <sys/timerfd.h>
#define REQUIRE(x) do{if(!(x)){fprintf(stderr,"failed at %d\n",__LINE__);exit(1);}}while(0)
static int freeze;
static int delayed_set(int fd,int flags,const struct itimerspec *t,struct itimerspec *old){
    if(freeze){
        freeze=0;
        REQUIRE(!raise(SIGSTOP));
    }
    return timerfd_settime(fd,flags,t,old);
}
#define timerfd_settime delayed_set
#include "lease.h"
#undef timerfd_settime

static void test(int current){
    long long t0=r7_now(),prior=t0+200000000LL;
    int old=r7_absolute(prior);
    REQUIRE(old>=0);
    pid_t p=fork();REQUIRE(p>=0);
    if(!p){
        long long issued=r7_now();
        REQUIRE(issued>=t0&&issued<prior);
        freeze=1;
        if(!current){
            long long new_end=issued+R7_TTL;
            struct itimerspec ts={0};
            ts.it_value.tv_sec=new_end/R7_SECOND;
            ts.it_value.tv_nsec=new_end%R7_SECOND;
            REQUIRE(r7_now()<prior&&!delayed_set(old,TFD_TIMER_ABSTIME,&ts,NULL));
            uint64_t ticks;
            REQUIRE(read(old,&ticks,sizeof ticks)<0&&errno==EAGAIN&&r7_now()<new_end);
        }else{
            struct r7_timer live={old,prior};
            REQUIRE(!r7_extend(&live,issued,t0+R7_SECOND));
            REQUIRE(live.fd==-1&&live.end==0);
            REQUIRE(!r7_extend(&live,r7_now(),t0+R7_SECOND));
        }
        printf("PAUSE new=%d old_expired=1 refused=%d elapsed_ns=%lld\n",current,current,r7_now()-t0);
        fflush(stdout);
        _exit(0);
    }
    int s;
    REQUIRE(waitpid(p,&s,WUNTRACED)==p&&WIFSTOPPED(s)&&WSTOPSIG(s)==SIGSTOP);
    struct pollfd f={old,POLLIN,0};
    REQUIRE(poll(&f,1,1000)==1&&f.revents==POLLIN&&r7_now()>=prior);
    REQUIRE(!kill(p,SIGCONT)&&waitpid(p,&s,0)==p&&s==0);
    f.revents=0;
    REQUIRE(poll(&f,1,0)==current);
    REQUIRE(!close(old));
}
int main(void){
    if(!getuid()||!geteuid())return 99;
    (void)r7_supervise;
    test(0);test(1);
    return 0;
}
