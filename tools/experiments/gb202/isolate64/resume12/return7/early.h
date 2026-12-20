/* Only included in the disposable, loopback-only RETURN7 guest.
 * Remove the guest's single-use test table by its recorded numeric handle.
 * This worker never spawns an interpreter, service manager or child. */
#include <grp.h>
#include <linux/audit.h>
#include <linux/capability.h>
#include <linux/netlink.h>
#include <linux/netfilter/nfnetlink.h>
#include <linux/netfilter/nf_tables.h>

#define OK7(x) do { if(!(x)){printf("OPEN_ERROR line=%d errno=%d\n",__LINE__,errno);_exit(105);} } while(0)
#define RULE7(n) BPF_JUMP(BPF_JMP|BPF_JEQ|BPF_K,SYS_##n,0,1),BPF_STMT(BPF_RET|BPF_K,SECCOMP_RET_ALLOW)

static void seal7(void){
    for(int i=0;i<64;i++){
        int flag=prctl(PR_CAPBSET_READ,i,0,0,0);
        if(flag<0){OK7(errno==EINVAL);break;}
        if(flag)OK7(!prctl(PR_CAPBSET_DROP,i,0,0,0));
    }
    OK7(!prctl(PR_SET_KEEPCAPS,1,0,0,0)&&!setgroups(0,NULL));
    OK7(!setresgid(65534,65534,65534)&&!setresuid(65534,65534,65534));
    struct __user_cap_header_struct h={.version=_LINUX_CAPABILITY_VERSION_3};
    struct __user_cap_data_struct d[2]={{0}};
    d[0].permitted=d[0].effective=1U<<CAP_NET_ADMIN;
    OK7(!syscall(SYS_capset,&h,d)&&!prctl(PR_SET_KEEPCAPS,0,0,0,0));
    OK7(!prctl(PR_SET_NO_NEW_PRIVS,1,0,0,0));
    struct sock_filter allow[]={
        BPF_STMT(BPF_LD|BPF_W|BPF_ABS,offsetof(struct seccomp_data,arch)),
        BPF_JUMP(BPF_JMP|BPF_JEQ|BPF_K,AUDIT_ARCH_X86_64,1,0),
        BPF_STMT(BPF_RET|BPF_K,SECCOMP_RET_KILL_PROCESS),
        BPF_STMT(BPF_LD|BPF_W|BPF_ABS,offsetof(struct seccomp_data,nr)),
        RULE7(exit_group),RULE7(exit),RULE7(read),RULE7(write),RULE7(close),
        RULE7(poll),RULE7(clock_gettime),RULE7(timerfd_create),RULE7(timerfd_settime),
        RULE7(sendto),RULE7(recvfrom),RULE7(accept4),RULE7(connect),RULE7(shutdown),
        BPF_STMT(BPF_RET|BPF_K,SECCOMP_RET_ERRNO|EPERM)
    };
    struct sock_fprog program={sizeof allow/sizeof allow[0],allow};
    OK7(!prctl(PR_SET_SECCOMP,SECCOMP_MODE_FILTER,&program));
    /* Negative control, no clock syscall. */
    OK7(syscall(SYS_getppid)==-1&&errno==EPERM);
}

struct hdr7 {struct nlmsghdr n; struct nfgenmsg g;};
static struct hdr7 header7(int type,int flags,int seq,int family,int subsystem){
    return (struct hdr7){
        .n={.nlmsg_len=sizeof(struct hdr7),.nlmsg_type=type,.nlmsg_flags=NLM_F_REQUEST|flags,.nlmsg_seq=seq},
        .g={.nfgen_family=family,.version=NFNETLINK_V0,.res_id=htons(subsystem)}};
}
static void remove7(int fd,unsigned long long handle){
    struct {struct hdr7 start,del;struct nlattr attr;unsigned char value[8];struct hdr7 end;} batch={0};
    _Static_assert(sizeof batch==72,"netlink framing");
    batch.start=header7(NFNL_MSG_BATCH_BEGIN,0,1,AF_UNSPEC,NFNL_SUBSYS_NFTABLES);
    batch.del=header7((NFNL_SUBSYS_NFTABLES<<8)|NFT_MSG_DELTABLE,NLM_F_ACK,2,AF_INET,0);
    batch.attr.nla_len=12;batch.attr.nla_type=NFTA_TABLE_HANDLE;
    batch.del.n.nlmsg_len+=12;
    for(int i=0;i<8;i++)batch.value[i]=(handle>>(56-8*i))&255U;
    batch.end=header7(NFNL_MSG_BATCH_END,0,3,AF_UNSPEC,NFNL_SUBSYS_NFTABLES);
    OK7(send(fd,&batch,sizeof batch,MSG_NOSIGNAL)==sizeof batch);
    struct pollfd f={fd,POLLIN,0};
    OK7(poll(&f,1,1500)==1&&f.revents==POLLIN);
    struct sockaddr_nl from={0};socklen_t size=sizeof from;
    union {struct nlmsghdr n;unsigned char b[4096];} msg;
    int n=recvfrom(fd,&msg,sizeof msg,MSG_TRUNC,(void*)&from,&size);
    OK7(n>0&&n<=(int)sizeof msg&&size==sizeof from&&from.nl_family==AF_NETLINK&&!from.nl_pid&&!from.nl_groups);
    OK7(NLMSG_OK(&msg.n,n)&&msg.n.nlmsg_type==NLMSG_ERROR&&msg.n.nlmsg_seq==2&&
        msg.n.nlmsg_len==(unsigned)n&&msg.n.nlmsg_len>=NLMSG_LENGTH(sizeof(struct nlmsgerr)));
    struct nlmsgerr err;memcpy(&err,NLMSG_DATA(&msg.n),sizeof err);
    if(err.error)printf("OPEN_NACK=%d\n",err.error);
    OK7(!err.error&&err.msg.nlmsg_seq==2&&err.msg.nlmsg_type==batch.del.n.nlmsg_type);
    OK7(!close(fd));
}

static void delay7(void){
    int fd=r7_absolute(r7_now()+4200000000LL);
    struct pollfd f={fd,POLLIN,0};
    OK7(fd>=0&&poll(&f,1,5000)==1&&f.revents==POLLIN&&!close(fd));
}

/* The test delay ends on its own absolute timer, independent of the writer. */
static _Noreturn void opener7(int input,int ready,int proof,long long birth){
    OK7(isolated()&&getppid()>1);
    int pid=getpid();
    char v[40],*end;
    OK7(readbuf("/run/r7.handle",v,sizeof v));
    errno=0;
    unsigned long long handle=strtoull(v,&end,10);
    OK7(!errno&&handle>0&&!strcmp(end,"\n"));
    int fd=socket(AF_NETLINK,SOCK_RAW|SOCK_CLOEXEC,NETLINK_NETFILTER);
    struct sockaddr_nl kernel={.nl_family=AF_NETLINK};
    int c=socket(AF_INET,SOCK_STREAM|SOCK_CLOEXEC,0);
    OK7(c>=0&&fd>=0&&!connect(fd,(const void*)&kernel,sizeof kernel));
    seal7();
    long long last=0;
    int reason=r7_supervise(input,ready,birth+105*NS,&last);
    long long now=r7_now();
    close(input);
    if(!LATE_TCP)delay7();
    long long send_at=r7_now();
    remove7(fd,handle);
    long long ack=r7_now();
    OK7(!connect(c,(const void *)&local7,sizeof local7));
    int s=accept4(listener,NULL,NULL,SOCK_CLOEXEC);
    OK7(s>=0&&send(c,"b",1,MSG_NOSIGNAL)==1);
    long long request=r7_now();
    if(LATE_TCP)delay7();
    payload7(c,s,1);
    long long response=r7_now();
    printf("EARLY pid=%d phase=%d reason=%d last=%lld revoke=%lld send=%lld ack=%lld request=%lld response=%lld\n",
           pid,LATE_TCP,reason,last,now,send_at,ack,request,response);
    OK7(reason==R7_EXPIRED&&response-now<19*NS&&response-birth<125*NS);
    char b;
    _exit(read(proof,&b,1)==1&&b=='R'?75:102);
}
