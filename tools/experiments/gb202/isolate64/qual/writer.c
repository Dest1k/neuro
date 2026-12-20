/* CLOCKQUAL3. TCG-only fixture. No host or production use. */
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
static bool continuous(Stamp a,Stamp b,bool bounded) {
    int64_t m=b.mono-a.mono, w=b.wall-a.wall, u=b.boot-a.boot, r=b.raw-a.raw;
    return m>0 && (!bounded || m<TTL) && u>0 && (!bounded || u<TTL)
        && r>0 && w>0 && llabs(u-m)<MS && llabs(w-m)<3*MS
        && r<3600*NS && llabs(r-m)*1000000<=r*2101+MS*1000000;
}
static bool marker(const char *p) {
    return !strcmp(p,"TCG_ONLY") || !strcmp(p,"TCG_ONLY\n");
}
static bool command(char *line) {
    int count=0,qual=0;
    for (char *p=strtok(line," \t\r\n");p;p=strtok(NULL," \t\r\n")) {
        if (!strncmp(p,"sol_isolate2=",13)) {
            if (strcmp(p,"sol_isolate2=tcg-only")) return false;
            count++;
        }
        if (!strncmp(p,"qual3=",6)) {
            if (strcmp(p,"qual3=lab")) return false;
            qual++;
        }
    }
    return count==1 && qual==1;
}
static bool tcg(uint32_t c,const char *id,const char *vendor) {
    return (c&(1U<<31)) && !memcmp(id,"TCGTCGTCGTCG",12) && !strcmp(vendor,"QEMU\n");
}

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

extern int fence(void);
#define ROOT "/run/qual3"
#define BEFORE ROOT "/before"
#define SEALED ROOT "/sealed"
#define SAVED ROOT "/baseline"
#define SPENT ROOT "/spent"
#define RESET_MODE (ADJ_STATUS|ADJ_MAXERROR|ADJ_NANO|MAIN_MODE)
_Static_assert(RESET_MODE==0x6016 && (STA_NANO|STA_UNSYNC)==0x2040, "fixed lab ABI");
static int rootfd=-1;
static pid_t parent_pid;
static bool pre;
static bool late;
static bool passive;
static bool strict_base(Reading x) {
    return safe(x) && x.rate.tick==10000 && x.rate.freq==0 && x.flags==0x2040
        && x.state==TIME_ERROR && x.maxerr==16000000;
}
static bool residual(Reading x) {
    return safe(x) && x.rate.tick==10020 && x.rate.freq==0 && x.flags==0
        && x.state==TIME_OK && x.maxerr>0 && x.maxerr<16000000;
}
static void absent(const char *path) {
    struct stat st;
    REQ(lstat(path,&st)<0 && errno==ENOENT);
}
static void present(const char *path) {
    struct stat st;
    REQ(lstat(path,&st)==0 && S_ISREG(st.st_mode) && st.st_uid==0
        && st.st_nlink==1 && !(st.st_mode&0022));
}
static void same_root(void) {
    struct stat root,fp;
    REQ(lstat(ROOT,&root)==0 && S_ISDIR(root.st_mode) && (root.st_mode&07777)==0700
        && root.st_uid==0 && root.st_gid==0);
    REQ(fstat(rootfd,&fp)==0 && fp.st_dev==root.st_dev && fp.st_ino==root.st_ino);
}
static void parent_ok(void) {
    char link[96],target[128]={0};
    REQ(parent_pid>1 && getppid()==parent_pid);
    snprintf(link,sizeof(link),"/proc/%ld/exe",(long)parent_pid);
    REQ(readlink(link,target,sizeof(target)-1)>0 && !strcmp(target,"/supervisor"));
    struct stat file,actual;
    REQ(lstat("/supervisor",&file)==0 && S_ISREG(file.st_mode) && file.st_uid==0
        && !(file.st_mode&0022) && stat(link,&actual)==0
        && file.st_dev==actual.st_dev && file.st_ino==actual.st_ino);
}
static void boundary(void) {
    same_root();
    parent_ok();
    if (passive) return;
    if (pre) {
        present(BEFORE);
        absent(SEALED);
        absent(SPENT);
    } else {
        absent(BEFORE);
        present(SEALED);
    }
    REQ(fence()==1);
    REQ(getppid()==parent_pid);
}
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
    REQ(getuid()==0 && geteuid()==0 && sysconf(_SC_CLK_TCK)==100);
    char init[160]={0};
    REQ(readlink("/proc/1/exe",init,sizeof(init)-1)>0);
    REQ(!strcmp(init,"/usr/lib/systemd/systemd") || !strcmp(init,"/lib/systemd/systemd"));
    same_root();
    parent_ok();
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
static int64_t now(clockid_t id) {
    struct timespec t;
    REQ(clock_gettime(id,&t)==0);
    return (int64_t)t.tv_sec*NS+t.tv_nsec;
}
static Stamp stamp(void) {
    Stamp x={0};
    int64_t m=now(CLOCK_MONOTONIC);
    /* Stretch the real acquisition, never edit a timestamp or a readback. */
    if (late) while (now(CLOCK_MONOTONIC)-m < 330000) {}
    x.wall=now(CLOCK_REALTIME); x.boot=now(CLOCK_BOOTTIME);
    x.raw=now(CLOCK_MONOTONIC_RAW);
    if (late) while (now(CLOCK_MONOTONIC)-m < 660000) {}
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
    boundary();
    struct timex a={0},q={0},b={0};
    q.modes=ADJ_OFFSET_SS_READ;
    int first=adjtimex(&a),single=adjtimex(&q),last=adjtimex(&b);
    REQ(first>=0 && single>=0 && last>=0);
    REQ(a.tick==b.tick && a.freq==b.freq && a.status==b.status && first==last);
    REQ(a.offset==b.offset);
    Reading x={{b.tick,b.freq},stamp(),last,b.status,b.offset,q.offset,b.maxerror};
    boundary();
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

typedef struct { char boot[64]; Reading saved; } Baseline;
static void boot_id(char *dest) {
    text("/proc/sys/kernel/random/boot_id",dest,64,false);
    REQ(strlen(dest)==37);
}
static int reserve(const char *name) {
    same_root();
    int fd=open(name,O_CREAT|O_EXCL|O_WRONLY|O_NOFOLLOW|O_CLOEXEC,0600);
    REQ(fd>=0);
    return fd;
}
static void persist(int fd,const void *ptr,size_t size) {
    REQ(write(fd,ptr,size)==(ssize_t)size && fsync(fd)==0 && close(fd)==0);
    REQ(fsync(rootfd)==0);
    same_root();
}
static void get_record(const char *name,void *ptr,size_t size) {
    same_root();
    int fd=open(name,O_RDONLY|O_NOFOLLOW|O_CLOEXEC|O_NONBLOCK);
    struct stat st;
    REQ(fd>=0 && fstat(fd,&st)==0 && st.st_uid==0 && S_ISREG(st.st_mode)
        && (st.st_mode&07777)==0600 && st.st_nlink==1 && st.st_size==(off_t)size);
    REQ(read(fd,ptr,size)==(ssize_t)size && close(fd)==0);
}
static void claimed(void) {
    char mark[8];
    get_record(SPENT,mark,sizeof(mark));
    REQ(!memcmp(mark,"claimed\n",8));
}
static Baseline load(void) {
    Baseline state={0};
    char id[64];
    boot_id(id);
    get_record(SAVED,&state,sizeof(state));
    REQ(!memcmp(id,state.boot,37) && strict_base(state.saved));
    return state;
}
static void baseline(int timer) {
    boundary();
    Reading virgin=sample();
    info("VIRGIN",virgin);
    REQ(safe(virgin) && virgin.flags==STA_UNSYNC && virgin.state==TIME_ERROR
        && virgin.rate.tick==10000 && !virgin.rate.freq && virgin.maxerr==16000000);
    Baseline state={0};
    boot_id(state.boot);
    int fd=reserve(SAVED); /* even interrupted preparation cannot run twice */
    REQ(fsync(fd)==0 && fsync(rootfd)==0);
    struct timex nano={0};
    nano.modes=ADJ_NANO;
    check_cancel(timer);
    boundary();
    int status=adjtimex(&nano);
    boundary();
    REQ(status==TIME_ERROR);
    Reading a=sample();
    delay_ms(20);
    Reading b=sample();
    info("BASE",b);
    REQ(strict_base(a) && strict_base(b) && same(a.rate,b.rate)
        && continuous(virgin.t,a.t,true) && continuous(a.t,b.t,true));
    check_cancel(timer);
    state.saved=b;
    persist(fd,&state,sizeof(state));
    boundary();
    puts("PROBE BASELINE_OK");
}
static void restore(int timer,bool badread) {
    struct stat st;
    REQ(lstat(SPENT,&st)<0 && errno==ENOENT);
    boundary();
    Baseline base=load();
    Reading a=sample();
    delay_ms(20);
    Reading b=sample();
    info("FIRST",a);
    info("AFTER_EXIT",b);
    delta("BASE_TO_EXIT",base.saved.t,b.t);
    REQ(residual(a) && residual(b) && same(a.rate,b.rate)
        && continuous(base.saved.t,b.t,false) && continuous(a.t,b.t,true));
    boundary();
    persist(reserve(SPENT),"claimed\n",8);
    claimed();
    guest();
    boundary();
    check_cancel(timer);
    struct timex tx={0};
    tx.modes=RESET_MODE;
    tx.status=STA_UNSYNC;
    tx.maxerror=16000000;
    tx.tick=10000;
    tx.freq=0;
    printf("PROBE QUARANTINE modes=0x%x\n",tx.modes);
    Reading edge=sample();
    REQ(residual(edge) && same(edge.rate,b.rate)
        && continuous(b.t,edge.t,true) && continuous(a.t,edge.t,true));
    check_cancel(timer);
    boundary();
    int status=adjtimex(&tx);
    boundary();
    REQ(status==TIME_ERROR);
    Reading c=sample();
    info("IMMEDIATE",c);
    REQ(strict_base(c) && same(c.rate,base.saved.rate) && continuous(edge.t,c.t,true));
    delay_ms(1050);
    late=badread;
    Reading d=sample();
    info("AFTER_RETURN",d);
    delta("POST",c.t,d.t);
    delta("FOUR",a.t,d.t);
    check_cancel(timer);
    claimed();
    boundary();
    REQ(strict_base(d) && same(d.rate,base.saved.rate) && continuous(c.t,d.t,true)
        && continuous(a.t,d.t,true) && d.t.wall/NS>c.t.wall/NS && d.t.mono-c.t.mono>=NS);
    int64_t expiry_check=now(CLOCK_BOOTTIME)-a.t.boot;
    REQ(expiry_check>=d.t.boot-a.t.boot && expiry_check<TTL);
    printf("PROBE DECISION delta_ns=%"PRId64"\n",expiry_check);
    REQ(!badread);
    printf("PROBE RETURN_OK rate_write=1 exact=1 cancel=0 synced_claim=0 gpu=0\n");
}
static void audit(int timer) {
    boundary();
    claimed();
    Baseline base=load();
    Reading a=sample();
    delay_ms(20);
    Reading b=sample();
    info("FINAL",b);
    delta("AUDIT",a.t,b.t);
    REQ(strict_base(a) && strict_base(b) && same(a.rate,base.saved.rate)
        && same(b.rate,base.saved.rate) && continuous(a.t,b.t,true)
        && continuous(base.saved.t,b.t,false));
    check_cancel(timer);
    claimed();
    boundary();
    puts("PROBE AUDIT_OK write=0 exact=1 synced_claim=0 gpu=0");
}
int main(int argc,char **argv) {
    setvbuf(stdout,NULL,_IONBF,0);
    setvbuf(stderr,NULL,_IONBF,0);
    REQ(argc==2);
    const char *op=argv[1];
    pre=!strcmp(op,"baseline");
    passive=!strcmp(op,"observe");
    parent_pid=getppid();
    rootfd=open(ROOT,O_RDONLY|O_DIRECTORY|O_NOFOLLOW|O_CLOEXEC);
    REQ(rootfd>=0);
    guest();
    if (passive) {
        info("OBSERVE",sample());
    } else {
        /* Touch the vDSO and clock readers before the timed sequence. */
        (void)stamp();
        int timer=arm_cancel();
        if (pre) baseline(timer);
        else if (!strcmp(op,"restore") || !strcmp(op,"badread"))
            restore(timer,!strcmp(op,"badread"));
        else if (!strcmp(op,"audit")) audit(timer);
        else fail("unknown operation",__LINE__);
        check_cancel(timer);
        REQ(close(timer)==0);
    }
    REQ(close(rootfd)==0);
    return 0;
}
