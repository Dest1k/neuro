#include "fixture.h"
#define NEED(expr) do{if(!(expr)){dprintf(2,"CONTROLLER refused line=%d errno=%d\n",__LINE__,errno);return 9;}}while(0)
int main(int argc,char **argv){
    if(!isolated()||getppid()!=1||argc!=2)return 99;
    if(!strcmp(argv[1],"launch")){
        NEED(!renameat2(AT_FDCWD,ROOT "permit",AT_FDCWD,ROOT "used",RENAME_NOREPLACE));
        execl("/qchronyd","chronyd","-n","-d","-f","/etc/chrony-test.conf","-u","_chrony",NULL);
        return 8;
    }
    NEED(!strcmp(argv[1],"manage")&&claim(ROOT "manager"));
    pid_t p=fork();NEED(p>=0);
    if(!p){execl("/usr/bin/systemctl","systemctl","start","qclock.service",NULL);_exit(127);}
    int s;NEED(waitpid(p,&s,0)==p&&s==0);
    int fd=socket(AF_UNIX,SOCK_DGRAM|SOCK_CLOEXEC|SOCK_NONBLOCK,0);
    NEED(fd>=0);
    struct sockaddr_un to={.sun_family=AF_UNIX,.sun_path="/run/chrony/iso.sock"};
    long long t0=ns(CLOCK_MONOTONIC_RAW),w0=ns(CLOCK_REALTIME);
    unsigned n=0;
    while(ns(CLOCK_MONOTONIC_RAW)-t0<45*NS){
        struct {struct timeval tv;double offset;int pulse,leap,pad,magic;} x={.magic=0x534f434b};
        long long t=ns(CLOCK_MONOTONIC_RAW);
        NEED(!gettimeofday(&x.tv,NULL));
        x.offset=0.837+((t-t0)-(x.tv.tv_sec*NS+x.tv.tv_usec*1000-w0))/1e9;
        if(sendto(fd,&x,sizeof x,0,(void *)&to,sizeof to)==sizeof x)n++;
        else NEED(!n&&(errno==ENOENT||errno==ECONNREFUSED));
        usleep(200000);
    }
    return 7;
}
