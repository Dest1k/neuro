#include "fixture.h"
static int quiet(const char *p,int baseline) {
    char b[512],line[8192]; unsigned long long caps;
    snprintf(b,sizeof b,"/proc/%s/stat",p);
    if(!readbuf(b,line,sizeof line)) return 0;
    char *end=strrchr(line,')');unsigned long flags;
    (void)baseline;
    if(end && sscanf(end+1," %*c %*d %*d %*d %*d %*d %lu",&flags)==1 && (flags&0x200000))return 1;
    snprintf(b,sizeof b,"/proc/%s/exe",p);
    if(linkis(b,"/writer") || linkis(b,"/supervisor")) return 0;
    if(linkis(b,"/usr/bin/dbus-daemon") || linkis(b,"/usr/lib/systemd/systemd-timedated")){
        snprintf(b,sizeof b,"/proc/%s/status",p);
        if(!readbuf(b,line,sizeof line)) return 0;
        char *h=strstr(line,"CapBnd:");
        return h && sscanf(h,"CapBnd: %llx",&caps)==1 && !(caps & (1ULL<<25));
    }
    return 0;
}
int fence(void){
    int before=!access(ROOT "before",F_OK);
    static const char *names[]={"chrony","chronyd","systemd-timesyncd",
        "dbus-org.freedesktop.timesync1","qclock","qcontroller"};
    char buf[256];
    if(!isolated() || (!before && access(ROOT "sealed",F_OK)) ||
            access(ROOT "permit",F_OK)==0 || errno!=ENOENT) return 0;
    for(int i=0;i<(before?4:6);++i){
        snprintf(buf,sizeof buf,"/etc/systemd/system/%s.service",names[i]);
        if(!linkis(buf,"/dev/null")) return 0;
    }
    if(!before){
        struct stat st;
        if(stat("/qchronyd",&st) || (st.st_mode&0111) || access(ROOT "used",F_OK)) return 0;
        for(int i=4;i<6;i++){
            snprintf(buf,sizeof buf,"/sys/fs/cgroup/system.slice/%s.service/cgroup.events",names[i]);
            char events[512];errno=0;
            if(readbuf(buf,events,sizeof events)){
                if(!strstr(events,"populated 0\n"))return 0;
            }else if(errno!=ENOENT)return 0;
        }
    }
    DIR *dir=opendir("/proc");
    if(!dir)return 0;
    int valid=1;
    for(;;){
        errno=0;struct dirent *e=readdir(dir);
        if(!e){if(errno)valid=0;break;}
        char *end;long pid=strtol(e->d_name,&end,10);
        if(*end || pid<=1 || pid==getpid() || pid==getppid())continue;
        if(!quiet(e->d_name,before)){
            fprintf(stderr,"FENCE unexpected pid=%ld\n",pid);valid=0;break;
        }
    }
    return !closedir(dir) && valid;
}
