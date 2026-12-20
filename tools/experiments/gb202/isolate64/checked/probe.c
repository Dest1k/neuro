/* ISOLATE2. Linux x86_64 initramfs fixture. Do not execute on a host. */
#define _GNU_SOURCE
#include <errno.h>
#include <inttypes.h>
#include <stdint.h>
#include <stdbool.h>
#include <stdlib.h>
#include <stdio.h>
#include <string.h>
#include <sys/timex.h>

#define NS INT64_C(1000000000)
#define MS INT64_C(1000000)
#define SCALE INT64_C(65536)
#define TTL (1300*MS)
#define MAIN_MODE (ADJ_FREQUENCY|ADJ_TICK)
#define FORBIDDEN 0x083f
#define REQ(n) do { if (!(n)) fail(#n,__LINE__); } while (0)
static _Noreturn void fail(const char *test,int line) {
    fprintf(stderr,"PROBE REFUSED line=%d errno=%d check=%s\n",line,errno,test);
    exit(2);
}
typedef struct { int64_t tick, freq; } Rate;
typedef struct { int64_t mono,raw,boot,wall,spread; } Stamp;
typedef struct {
    Rate rate;
    Stamp t;
    int state, flags;
    int64_t offset, queued, maxerr;
} Reading;
static int64_t ppm16(Rate r) { return (r.tick-10000)*100*SCALE + r.freq; }
static bool same(Rate x, Rate y) { return x.tick==y.tick && x.freq==y.freq; }
static bool valid(Rate r) {
    return r.tick>=9000 && r.tick<=11000 && r.freq>=-500*SCALE && r.freq<=500*SCALE
        && 4*llabs(ppm16(r))<=8401*SCALE;
}
static bool safe(Reading x) {
    return valid(x.rate) && (x.state==0 || x.state==5) && x.flags>=0 && x.flags<=65535
        && !(x.flags&FORBIDDEN) && !x.offset && !x.queued
        && x.maxerr>=0 && x.maxerr<=16000000 && x.t.spread>=0 && x.t.spread<MS/2;
}
static bool original(Rate r) { return valid(r) && llabs(ppm16(r))<=100*SCALE; }
static bool high(Rate r) { return valid(r) && 10*llabs(ppm16(r))>1001*SCALE; }
static bool continuous(Stamp a,Stamp b,bool bounded) {
    int64_t m=b.mono-a.mono, w=b.wall-a.wall, u=b.boot-a.boot, r=b.raw-a.raw;
    return m>0 && (!bounded || m<TTL) && u>0 && (!bounded || u<TTL)
        && r>0 && w>0 && llabs(u-m)<MS && llabs(w-m)<3*MS
        && r<3600*NS && llabs(r-m)*1000000<=r*2101+MS*1000000;
}
static int decide(Rate base, Reading a, Reading b) {
    if (!original(base) || !safe(a) || !safe(b) || !same(a.rate,b.rate)
        || !continuous(a.t,b.t,true)) return -1;
    if (same(base,b.rate)) return 0;
    return high(b.rate)?1:-1;
}
static bool marker(const char *p) {
    return !strcmp(p,"TCG_ONLY") || !strcmp(p,"TCG_ONLY\n");
}
static bool command(char *line) {
    int count=0;
    for (char *p=strtok(line," \t\r\n");p;p=strtok(NULL," \t\r\n")) {
        if (!strncmp(p,"sol_isolate2=",13)) {
            if (strcmp(p,"sol_isolate2=tcg-only")) return false;
            count++;
        }
    }
    return count==1;
}
static bool tcg(uint32_t c,const char *id,const char *vendor) {
    return (c&(1U<<31)) && !memcmp(id,"TCGTCGTCGTCG",12) && !strcmp(vendor,"QEMU\n");
}
static struct timex rate_only(Rate r) {
    struct timex x={0};
    REQ(valid(r));
    x.modes=MAIN_MODE;
    x.tick=r.tick;
    x.freq=r.freq;
    return x;
}

#if defined(INVALIDATE) || defined(FAKE)
/* A laboratory variant, deliberately distinct from rate-only recovery. */
static bool lost(Reading x) {
    return safe(x) && x.state==TIME_ERROR && x.maxerr==16000000
        && (x.flags==STA_UNSYNC || x.flags==(STA_UNSYNC|STA_NANO));
}
static bool known(Reading base, Reading x) {
#ifdef RECOVER_NANO
    /* Only the observed post-chrony transition from NANO+UNSYNC to 0. */
    if (lost(base) && base.flags==(STA_NANO|STA_UNSYNC) && safe(x)
        && x.flags==0 && x.state==TIME_OK) return true;
#endif
    return lost(base) && safe(x) && ((x.flags==base.flags && x.state==TIME_ERROR)
        || (x.flags==(base.flags&~STA_UNSYNC) && x.state==TIME_OK));
}
static struct timex invalidate(Reading base,Reading edge,int needed) {
    REQ(known(base,edge) && (needed==0 || needed==1));
    struct timex tx={0};
    if (needed) tx=rate_only(base.rate);
    tx.modes|=ADJ_STATUS;
    tx.status=STA_UNSYNC;
#ifdef RECOVER_NANO
    if ((base.flags&STA_NANO) && !(edge.flags&STA_NANO)) tx.modes|=ADJ_NANO;
#endif
#ifndef FLAGS_ONLY
    tx.modes|=ADJ_MAXERROR;
    tx.maxerror=16000000;
#endif
    return tx;
}

#endif
#ifndef FAKE
#if !defined(__x86_64__) || defined(__ILP32__)
#error x86_64 ABI required
#endif
#include <unistd.h>
#include <time.h>
#include <fcntl.h>
#include <dirent.h>
#include <cpuid.h>
#include <signal.h>
#include <sys/timerfd.h>
#include <sys/stat.h>
#include <sys/wait.h>

_Static_assert(sizeof(long)==8 && MAIN_MODE==0x4002 && ADJ_OFFSET_SS_READ==0xa001,"timex ABI");
#define SAVED "/.sol-isolate2-baseline"
#define SPENT "/.sol-isolate2-consumed"
static void text(const char *path,char *buffer,size_t cap,bool controlled) {
    int fd=open(path,O_RDONLY|O_CLOEXEC|O_NOFOLLOW);
    REQ(fd>=0);
    if (controlled) {
        struct stat st;
        REQ(fstat(fd,&st)==0 && S_ISREG(st.st_mode) && st.st_uid==0
            && st.st_nlink==1 && !(st.st_mode&0022));
    }
    size_t n=0;
    while (n<cap-1) {
        ssize_t got=read(fd,buffer+n,cap-1-n);
        REQ(got>=0);
        if (!got) break;
        n+=(size_t)got;
    }
    REQ(close(fd)==0 && n>0 && n<cap-1 && !memchr(buffer,'\0',n));
    buffer[n]=0;
}
static void guest(void) {
    uint32_t a,b,c,d,flags;
    char id[12],line[8192],vendor[64],mark[32];
    REQ(getuid()==0 && geteuid()==0 && getppid()==1 && sysconf(_SC_CLK_TCK)==100);
    REQ(__get_cpuid(1,&a,&b,&c,&d));
    flags=c;
    __cpuid(0x40000000,a,b,c,d);
    memcpy(id,&b,4); memcpy(id+4,&c,4); memcpy(id+8,&d,4);
    text("/sys/class/dmi/id/sys_vendor",vendor,sizeof(vendor),false);
    REQ(tcg(flags,id,vendor));
    text("/proc/cmdline",line,sizeof(line),false);
    REQ(command(line));
    text("/etc/sol-isolate2",mark,sizeof(mark),true);
    REQ(marker(mark));
}
static void solo(pid_t exempt) {
    DIR *dir=opendir("/proc");
    REQ(dir);
    for (;;) {
        errno=0;
        struct dirent *e=readdir(dir);
        if (!e) { REQ(!errno); break; }
        char *end;
        long pid=strtol(e->d_name,&end,10);
        if (*end || pid<=1 || pid==getpid() || pid==exempt) continue;
        char path[80],line[4096];
        snprintf(path,sizeof(path),"/proc/%ld/stat",pid);
        text(path,line,sizeof(line),false);
        char *p=strrchr(line,')');
        unsigned long flags=0;
        REQ(p && sscanf(p+1," %*c %*d %*d %*d %*d %*d %lu",&flags)==1);
        REQ(flags & 0x00200000UL); /* PF_KTHREAD */
    }
    REQ(closedir(dir)==0);
}
static int64_t now(clockid_t id) {
    struct timespec t;
    REQ(clock_gettime(id,&t)==0);
    return (int64_t)t.tv_sec*NS+t.tv_nsec;
}
static Stamp stamp(void) {
    Stamp x={0};
    int64_t m=now(CLOCK_MONOTONIC);
    x.wall=now(CLOCK_REALTIME); x.boot=now(CLOCK_BOOTTIME);
    x.raw=now(CLOCK_MONOTONIC_RAW);
    x.spread=now(CLOCK_MONOTONIC)-m;
    x.mono=m+x.spread/2;
    return x;
}
static void delay_ms(int ms) {
    struct timespec t={ms/1000,(ms%1000)*MS};
    while (nanosleep(&t,&t)<0) REQ(errno==EINTR);
}
static int arm_cancel(void) {
    int fd=timerfd_create(CLOCK_REALTIME,TFD_CLOEXEC|TFD_NONBLOCK);
    REQ(fd>=0);
    struct itimerspec expiry={0};
    expiry.it_value.tv_sec=now(CLOCK_REALTIME)/NS+3600;
    REQ(timerfd_settime(fd,TFD_TIMER_ABSTIME|TFD_TIMER_CANCEL_ON_SET,&expiry,NULL)==0);
    return fd;
}
static void check_cancel(int fd) {
    uint64_t count;
    ssize_t n=read(fd,&count,sizeof(count));
    REQ(n<0 && errno==EAGAIN);
}
static Reading sample(void) {
    struct timex a={0},q={0},b={0};
    q.modes=ADJ_OFFSET_SS_READ;
    int first=adjtimex(&a),single=adjtimex(&q),last=adjtimex(&b);
    REQ(first>=0 && single>=0 && last>=0);
    REQ(a.tick==b.tick && a.freq==b.freq && a.status==b.status && first==last);
    REQ(a.offset==b.offset);
    Reading x={{b.tick,b.freq},stamp(),last,b.status,b.offset,q.offset,b.maxerror};
    return x;
}
static void info(const char *label, Reading x) {
    printf("PROBE %s tick=%"PRId64" freq_scaled=%"PRId64" net_scaled=%"PRId64
        " state=%d flags=0x%x phase=%"PRId64" queue_us=%"PRId64
        " maxerror_us=%"PRId64" stamp_span_ns=%"PRId64" safe=%d\n",
        label,x.rate.tick,x.rate.freq,valid(x.rate)?ppm16(x.rate):INT64_MIN,
        x.state,x.flags,x.offset,x.queued,x.maxerr,x.t.spread,safe(x));
}
static void delta(const char *label,Stamp a,Stamp b) {
    int64_t m=b.mono-a.mono;
    printf("PROBE %s mono_ns=%"PRId64" wall_minus_mono_ns=%"PRId64
        " boot_minus_mono_ns=%"PRId64" mono_minus_raw_ns=%"PRId64"\n",
        label,m,b.wall-a.wall-m,b.boot-a.boot-m,m-b.raw+a.raw);
}
static void set_rate(Rate r) {
    struct timex x=rate_only(r);
    REQ(adjtimex(&x)>=0);
}
typedef struct { char boot[64]; Reading saved; } Baseline;
static void record(const char *name,const void *ptr,size_t length) {
    int fd=open(name,O_CREAT|O_EXCL|O_WRONLY|O_NOFOLLOW|O_CLOEXEC,0600);
    REQ(fd>=0 && write(fd,ptr,length)==(ssize_t)length && fsync(fd)==0 && close(fd)==0);
}
static void boot_id(char *dest) {
    text("/proc/sys/kernel/random/boot_id",dest,64,false);
    REQ(strlen(dest)==37);
}
static void unused(void) {
    struct stat st;
    REQ(lstat(SPENT,&st)<0 && errno==ENOENT);
}
static Baseline load(void) {
    Baseline state={0};
    char id[64];
    boot_id(id);
    int fd=open(SAVED,O_RDONLY|O_NOFOLLOW|O_CLOEXEC);
    struct stat st;
    REQ(fd>=0 && fstat(fd,&st)==0 && st.st_uid==0 && S_ISREG(st.st_mode)
        && (st.st_mode&0777)==0600 && st.st_nlink==1 && st.st_size==(off_t)sizeof(state));
    REQ(read(fd,&state,sizeof(state))==(ssize_t)sizeof(state) && close(fd)==0);
    REQ(!memcmp(id,state.boot,37) && safe(state.saved) && original(state.saved.rate));
    return state;
}
static void baseline(void) {
    guest(); unused(); solo(0);
#ifdef NANO_FIXTURE
    struct timex nano={.modes=ADJ_NANO};
    REQ(adjtimex(&nano)==TIME_ERROR);
#endif
    Baseline state={0};
    boot_id(state.boot);
    Reading a=sample();
    delay_ms(20);
    Reading b=sample();
    info("BASE",b);
    REQ(decide(a.rate,a,b)==0);
    state.saved=b;
    record(SAVED,&state,sizeof(state));
    puts("PROBE BASELINE_OK");
}
static void restore(int timer) {
    guest(); unused(); solo(0);
    Baseline base=load();
    Reading a=sample();
    delay_ms(20);
    Reading b=sample();
    info("AFTER_EXIT",b);
    delta("BASE_TO_EXIT",base.saved.t,b.t);
    REQ(continuous(base.saved.t,b.t,false));
    int needed=decide(base.saved.rate,a,b);
    REQ(needed>=0);
#ifdef INVALIDATE
    REQ(known(base.saved,a) && known(base.saved,b) && a.flags==b.flags);
#endif
    record(SPENT,"claimed\n",8);
    guest(); solo(0); check_cancel(timer);
    Reading edge=sample();
    REQ(decide(base.saved.rate,b,edge)==needed && continuous(a.t,edge.t,true));
#ifdef INVALIDATE
    REQ(known(base.saved,edge) && edge.flags==b.flags);
    struct timex tx=invalidate(base.saved,edge,needed);
    printf("PROBE QUARANTINE modes=0x%x\n",tx.modes);
    check_cancel(timer);
    REQ(adjtimex(&tx)==TIME_ERROR);
#else
    if (needed) set_rate(base.saved.rate);
#endif
    Reading c=sample();
    REQ(safe(c) && same(c.rate,base.saved.rate) && continuous(edge.t,c.t,true));
#ifdef INVALIDATE
    info("IMMEDIATE",c);
    REQ(lost(c) && c.flags==base.saved.flags);
#endif
    delay_ms(1050);
    Reading d=sample();
    info("AFTER_RETURN",d);
    delta("POST",c.t,d.t);
    check_cancel(timer);
    solo(0);
    REQ(safe(d) && same(d.rate,base.saved.rate) && continuous(c.t,d.t,true)
        && continuous(a.t,d.t,true) && d.t.wall/NS>c.t.wall/NS);
#ifdef INVALIDATE
    REQ(lost(d) && d.flags==base.saved.flags);
#endif
    printf("PROBE RETURN_OK rate_write=%d exact=1 cancel=0 synced_claim=0 gpu=0\n",needed);
}
static void synthetic(int sign,int timer) {
    baseline();
    Baseline base=load();
    Rate altered={10000+sign*19,sign*25*SCALE};
    pid_t parent=getpid(),child=fork();
    REQ(child>=0);
    if (!child) {
        REQ(getppid()==parent);
        solo(parent);
        Reading before=sample();
        REQ(safe(before) && same(before.rate,base.saved.rate));
        set_rate(altered);
        delay_ms(100);
        REQ(kill(getpid(),SIGKILL)==0);
        _exit(3);
    }
    int status;
    REQ(waitpid(child,&status,0)==child && WIFSIGNALED(status) && WTERMSIG(status)==SIGKILL);
    Reading x=sample();
    info("KILLED",x);
    REQ(safe(x) && same(x.rate,altered));
    restore(timer);
}
int main(int argc,char **argv) {
    setvbuf(stdout,NULL,_IONBF,0);
    guest();
    REQ(argc==1 || argc==2);
    const char *op=argc==1?"selftest":argv[1];
    if (!strcmp(op,"verify")) {
        Baseline saved=load();
        Reading x=sample();
        info("FINAL",x);
        REQ(safe(x) && same(x.rate,saved.saved.rate));
#ifdef INVALIDATE
        REQ(lost(x) && x.flags==saved.saved.flags);
#endif
        return 0;
    }
    if (!strcmp(op,"observe")) { info("OBSERVE",sample()); return 0; }
    int timer=arm_cancel();
    if (!strcmp(op,"baseline")) baseline();
    else if (!strcmp(op,"restore")) restore(timer);
    else if (!strcmp(op,"selftest")) synthetic(1,timer);
    else if (!strcmp(op,"selftest-minus")) synthetic(-1,timer);
    else fail("unknown operation",__LINE__);
    check_cancel(timer);
    REQ(close(timer)==0);
    return 0;
}
#else
#include "fake.inc"
#endif
