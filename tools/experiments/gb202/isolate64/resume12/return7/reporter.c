/* QEMU TCG only. Final, unprivileged phase of the opener.
 * A private pipe delays completion without holding any service lock. */
#include "fixture.h"
#include <stddef.h>
#include <sys/prctl.h>
#include <linux/filter.h>
#include <linux/seccomp.h>
#include <linux/audit.h>
#include <grp.h>

int main(void){
    if(!isolated()||getppid()<=1)return 96;
    char line[256];
    if(!readbuf("/proc/self/cgroup",line,sizeof line)||
       strcmp(line,"0::/system.slice/isolate2-test.service\n"))return 97;
    for(int i=0;i<64;i++){
        int flag=prctl(PR_CAPBSET_READ,i,0,0,0);
        if(flag<0){if(errno!=EINVAL)return 98;break;}
        if(flag&&prctl(PR_CAPBSET_DROP,i,0,0,0))return 99;
    }
    if(setgroups(0,NULL)||setresgid(65534,65534,65534)||setresuid(65534,65534,65534)||
       prctl(PR_SET_NO_NEW_PRIVS,1,0,0,0)||close_range(4,~0U,0))return 100;
    struct sock_filter allow[]={
        BPF_STMT(BPF_LD|BPF_W|BPF_ABS,offsetof(struct seccomp_data,arch)),
        BPF_JUMP(BPF_JMP|BPF_JEQ|BPF_K,AUDIT_ARCH_X86_64,1,0),
        BPF_STMT(BPF_RET|BPF_K,SECCOMP_RET_KILL_PROCESS),
        BPF_STMT(BPF_LD|BPF_W|BPF_ABS,offsetof(struct seccomp_data,nr)),
        BPF_JUMP(BPF_JMP|BPF_JEQ|BPF_K,SYS_exit_group,3,0),
        BPF_JUMP(BPF_JMP|BPF_JEQ|BPF_K,SYS_exit,2,0),
        BPF_JUMP(BPF_JMP|BPF_JEQ|BPF_K,SYS_read,1,0),
        BPF_STMT(BPF_RET|BPF_K,SECCOMP_RET_KILL_PROCESS),
        BPF_STMT(BPF_RET|BPF_K,SECCOMP_RET_ALLOW)
    };
    struct sock_fprog program={sizeof allow/sizeof allow[0],allow};
    if(prctl(PR_SET_SECCOMP,SECCOMP_MODE_FILTER,&program))return 101;
    char c=0;
    _exit(read(3,&c,1)==1&&c=='R'?75:102);
}
