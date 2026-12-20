/* Private single-boot TCG fixture, executed by systemd inside the guest only. */
#define _GNU_SOURCE
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>
#include <stdbool.h>
#include <string.h>
#include <unistd.h>
#include <time.h>
#include <signal.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <sys/socket.h>
#include <sys/wait.h>
#include <sys/un.h>
#include <sys/time.h>
#include <sys/timex.h>
#include <sys/timerfd.h>
#include <sys/reboot.h>
#include <cpuid.h>
#define ROOT "/run/qual3/"
#define NS 1000000000LL
static inline int readbuf(const char *p,char *b,size_t size) {
    int fd=open(p,O_CLOEXEC|O_RDONLY|O_NOFOLLOW);
    if(fd<0) return 0;
    ssize_t n=read(fd,b,size-1);
    close(fd);
    if(n<=0 || n >= (ssize_t)size-1) return 0;
    b[n]=0;
    return 1;
}
static inline int linkis(const char *path,const char *wanted){
    char b[512];
    ssize_t n=readlink(path,b,sizeof b);
    return n==(ssize_t)strlen(wanted) && !memcmp(b,wanted,n);
}
static inline int isolated(void){
    char buf[8192],sig[12];
    unsigned a,b,c,d;
    if(getuid()||geteuid()||!__get_cpuid(1,&a,&b,&c,&d)||!(c>>31)) return 0;
    __cpuid(0x40000000,a,b,c,d);
    memcpy(sig,&b,4);memcpy(sig+4,&c,4);memcpy(sig+8,&d,4);
    return !memcmp(sig,"TCGTCGTCGTCG",12) &&
        readbuf("/sys/class/dmi/id/sys_vendor",buf,sizeof buf)&&!strcmp(buf,"QEMU\n") &&
        readbuf("/etc/sol-isolate2",buf,sizeof buf)&&!strcmp(buf,"TCG_ONLY\n") &&
        readbuf("/proc/sys/kernel/osrelease",buf,sizeof buf)&&!strcmp(buf,"6.8.0-155-generic\n") &&
        linkis("/proc/1/exe","/usr/lib/systemd/systemd") &&
        readbuf("/proc/cmdline",buf,sizeof buf)&&strstr(buf," sol_isolate2=tcg-only ") &&
        strstr(buf," qual3=lab ");
}
static inline int claim(const char *path) {
    int fd=open(path,O_NOFOLLOW|O_WRONLY|O_CREAT|O_EXCL|O_CLOEXEC,0600);
    if(fd<0)return 0;
    int ok=write(fd,"one\n",4)==4 && !fsync(fd);
    return close(fd)==0 && ok;
}
static inline long long ns(clockid_t clock){
    struct timespec t;
    if(clock_gettime(clock,&t)) _exit(92);
    return t.tv_sec*NS+t.tv_nsec;
}
