/* QEMU-only adapter. No external interface. The socket under test lives on lo. */
#include <netinet/in.h>
#include "lease.h"
static int frozen_owner,missing_ack,brake,listener;
static pid_t manager,opening,alarm_child;
static long long gate_start;
static const struct sockaddr_in local7={.sin_family=AF_INET,.sin_port=__builtin_bswap16(18107),
                                        .sin_addr={.s_addr=__builtin_bswap32(INADDR_LOOPBACK)}};
static void gate(const char *action){
    pid_t p=fork();CHECK(p>=0);
    if(!p){execl("/bin/busybox","busybox","sh","/gate",action,NULL);_exit(98);}
    int s;CHECK(waitpid(p,&s,0)==p&&s==0);
}
static int dial7(int block){
    int fd=socket(AF_INET,SOCK_STREAM|SOCK_CLOEXEC|(block?SOCK_NONBLOCK:0),0);
    CHECK(fd>=0);
    int rc=connect(fd,(const void *)&local7,sizeof local7);
    if(!block){CHECK(!rc);return fd;}
    CHECK(rc<0&&errno==EINPROGRESS);
    struct pollfd f[2]={{fd,POLLOUT,0},{listener,POLLIN,0}};
    CHECK(!poll(f,2,120)&&!close(fd));
    gate("hits");return -1;
}
static void payload7(int client,int server,int n){
    char request[8],b[1024],v[1024];
    CHECK(send(client,"ody",3,MSG_NOSIGNAL)==3&&!shutdown(client,SHUT_WR));
    CHECK(recv(server,request,4,MSG_WAITALL)==4&&!memcmp(request,"body",4));
    CHECK(!recv(server,request,1,0));
    for(int k=0;k<n;k++){
        for(int i=0;i<1024;i++)b[i]=(char)(k*13+i);
        CHECK(send(server,b,sizeof b,MSG_NOSIGNAL)==sizeof b);
        CHECK(recv(client,v,sizeof v,MSG_WAITALL)==sizeof v&&!memcmp(v,b,sizeof b));
    }
    CHECK(!shutdown(server,SHUT_WR)&&!recv(client,v,1,0));
    CHECK(!close(client)&&!close(server));
    struct pollfd f={listener,POLLIN,0};
    CHECK(poll(&f,1,0)==0);
}
static void session7(int cut){
    int c=dial7(0),s=accept4(listener,NULL,NULL,SOCK_CLOEXEC);
    CHECK(s>=0&&send(c,"b",1,MSG_NOSIGNAL)==1);
    if(cut){
        gate_start=r7_now();gate("apply");dial7(1);
    }
    payload7(c,s,cut?64:1);
    printf("TCP cut=%d bytes=%d exact=1 eof=1 pending=0\n",cut,cut?65536:1024);
}
static void operator7(int a,int b){
    for(;;){
        usleep(100000);
        long long issued=r7_now();
        if(!access(ROOT "break",F_OK)){
            if(!frozen_owner)_exit(70);
            printf("CONTROL pause_after_check=%lld\n",issued);
            raise(SIGSTOP);
            int ra=send(a,&issued,sizeof issued,MSG_NOSIGNAL);
            int rb=send(b,&issued,sizeof issued,MSG_NOSIGNAL);
            printf("CONTROL late_delivery=%d,%d delay_ns=%lld\n",ra,rb,r7_now()-issued);
            _exit(71);
        }
        if(send(a,&issued,sizeof issued,MSG_NOSIGNAL)!=sizeof issued||
           send(b,&issued,sizeof issued,MSG_NOSIGNAL)!=sizeof issued)_exit(72);
    }
}
static void prearm7(void){
    gate("prepare");
    int a[2],b[2],ack[2],stop[2];int type=SOCK_SEQPACKET|SOCK_NONBLOCK|SOCK_CLOEXEC;
    CHECK(!socketpair(AF_UNIX,type,0,a)&&!socketpair(AF_UNIX,type,0,b));
    CHECK(!pipe2(ack,O_CLOEXEC)&&!pipe2(stop,O_CLOEXEC|O_NONBLOCK));
    long long t=r7_now();
    opening=fork();CHECK(opening>=0);
    if(!opening){
        close(a[1]);close(b[0]);close(b[1]);close(ack[0]);close(stop[0]);close(stop[1]);
        long long last=0;
        int reason=r7_supervise(a[0],ack[1],t+105*NS,&last);
        long long now=r7_now();
        close(a[0]);
        gate("open");
        long long verified=r7_now();
        printf("RELEASE reason=%d last=%lld revoke=%lld absent=%lld\n",reason,last,now,verified);
        CHECK(reason==(frozen_owner?R7_EXPIRED:R7_LOST)&&now>=last&&verified>now&&
              verified-now<19*NS&&verified-t<125*NS);
        _exit(0);
    }
    alarm_child=fork();CHECK(alarm_child>=0);
    if(!alarm_child){
        close(a[0]);close(a[1]);close(b[1]);close(ack[0]);close(stop[0]);
        long long last=0;
        int reason=r7_supervise(b[0],ack[1],t+176*NS,&last);
        long long now=r7_now();
        close(b[0]);close(stop[1]); /* irreversible EOF, even if this process exits */
        printf("REVOKE reason=%d last=%lld revoke=%lld\n",reason,last,now);
        CHECK(reason==(frozen_owner?R7_EXPIRED:R7_LOST)&&now>=last&&now-t<177*NS);
        _exit(0);
    }
    close(a[0]);close(b[0]);close(ack[1]);close(stop[1]);
    brake=stop[0];
    struct pollfd f={ack[0],POLLIN,0};char c;
    for(int i=0;i<2;++i)CHECK(poll(&f,1,450)==1&&read(ack[0],&c,1)==1&&c=='A');
    close(ack[0]);
    manager=fork();CHECK(manager>=0);
    if(!manager){close(brake);operator7(a[1],b[1]);_exit(73);}
    close(a[1]);close(b[1]);
    listener=socket(AF_INET,SOCK_STREAM|SOCK_CLOEXEC,0);
    CHECK(listener>=0&&!bind(listener,(const void *)&local7,sizeof local7)&&!listen(listener,8));
    printf("ARM local=2 hard_open_s=105 hard_return_s=176 birth=%lld\n",t);
    session7(1);
    CHECK(r7_now()-t<5*NS);
}
static void confirm7(void){
    int s;
    CHECK(waitpid(opening,&s,0)==opening&&!s);
    CHECK(waitpid(alarm_child,&s,0)==alarm_child&&!s);
    if(frozen_owner){
        CHECK(waitpid(manager,&s,WUNTRACED)==manager&&WIFSTOPPED(s)&&WSTOPSIG(s)==SIGSTOP);
        CHECK(!kill(manager,SIGCONT));
    }
    CHECK(waitpid(manager,&s,0)==manager&&WIFEXITED(s)&&WEXITSTATUS(s)==(frozen_owner?71:70));
    gate("late");
    session7(0);
    CHECK(!close(listener)&&!close(brake));
    long long end=r7_now();
    CHECK(gate_start>0&&end>gate_start&&end-gate_start<125*NS);
    printf("OPEN_CONFIRMED first=%lld finish=%lld interval_ns=%lld\n",gate_start,end,end-gate_start);
}
