/* Local one-way lease. One authorized writer holds a private connected channel.
 * A consumer ends permanently on loss, ambiguous input, or expiry. */
#ifndef R7_LEASE_H
#define R7_LEASE_H
#include <time.h>
#include <poll.h>
#include <limits.h>
#include <unistd.h>
#include <sys/socket.h>
#include <sys/timerfd.h>
#define R7_TTL 700000000LL
#define R7_MAX_AGE 50000000LL
#define R7_SECOND 1000000000LL
struct r7_timer { int fd; long long end; };
static int r7_absolute(long long end){
    if(end<=0)return -1;
    int fd=timerfd_create(CLOCK_BOOTTIME,TFD_CLOEXEC|TFD_NONBLOCK);
    if(fd<0)return -1;
    struct itimerspec ts={0};
    ts.it_value.tv_sec=end/R7_SECOND;
    ts.it_value.tv_nsec=end%R7_SECOND;
    if(timerfd_settime(fd,TFD_TIMER_ABSTIME,&ts,NULL)){close(fd);return -1;}
    return fd;
}
static long long r7_now(void){
    struct timespec t;
    if(clock_gettime(CLOCK_BOOTTIME,&t)||t.tv_sec<0||t.tv_sec>LLONG_MAX/R7_SECOND-1)return -1;
    return t.tv_sec*R7_SECOND+t.tv_nsec;
}
/* Prepare a new fd while retaining the old one. The final check after staging
 * is the linearization point. Failure consumes the local permit permanently.
 * A caller may never dispatch directly on this result without a fresh check. */
static int r7_extend(struct r7_timer *live,long long sample,long long hard){
    long long previous=live->end,now=r7_now();
    int old=live->fd;
    live->fd=-1;live->end=0;
    if(old<0)return 0;
    if(sample<=0||sample>LLONG_MAX-R7_TTL||sample>now||now-sample>=R7_MAX_AGE||
       previous<=now||hard<=now||sample+R7_TTL<=previous){close(old);return 0;}
    long long until=sample+R7_TTL;
    if(until>hard)until=hard;
    int candidate=r7_absolute(until);
    if(candidate<0){close(old);return 0;}
    struct pollfd prev={old,POLLIN,0};
    live->fd=candidate;live->end=until;
    int ready=poll(&prev,1,0);
    long long commit=r7_now();
    if(ready||commit<now||commit>=previous||commit>=until||commit-sample>=R7_MAX_AGE){
        live->fd=-1;live->end=0;
        close(old);close(candidate);return 0;
    }
    close(old);
    return 1;
}
enum r7_reason { R7_ERROR, R7_LOST, R7_EXPIRED, R7_STALE };
static enum r7_reason r7_supervise(int input,int ready,long long hard,long long *last){
    long long first=r7_now();
    if(first<=0||first>LLONG_MAX-R7_TTL||hard<=first+R7_TTL)return R7_ERROR;
    struct r7_timer t={r7_absolute(first+R7_TTL),first+R7_TTL};
    int limit=r7_absolute(hard);
    if(t.fd<0||limit<0||write(ready,"A",1)!=1)return R7_ERROR;
    *last=first;
    for(;;){
        struct pollfd f[3]={{t.fd,POLLIN,0},{limit,POLLIN,0},{input,POLLIN,0}};
        int n=poll(f,3,-1);
        long long now=r7_now();
        if(n<1||now<*last)return R7_ERROR;
        if(f[0].revents||f[1].revents||now>=t.end||now>=hard)return R7_EXPIRED;
        if(f[2].revents!=POLLIN)return R7_LOST;
        long long sample=0;
        if(recv(input,&sample,sizeof sample,MSG_DONTWAIT|MSG_TRUNC)!=sizeof sample)return R7_LOST;
        if(!r7_extend(&t,sample,hard))return R7_STALE;
        *last=sample;
    }
}
#endif
