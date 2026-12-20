/* Supervise only the disposable guest's own direct child. No host tracing. */
#include <sys/ptrace.h>
#include <sys/user.h>
#include <sys/uio.h>
#include <stddef.h>
#include <sys/prctl.h>
#include <linux/filter.h>
#include <linux/seccomp.h>
static void child_trace(void){
    struct sock_filter rules[]={
        BPF_STMT(BPF_LD|BPF_W|BPF_ABS,offsetof(struct seccomp_data,nr)),
#define MATCH(n) BPF_JUMP(BPF_JMP|BPF_JEQ|BPF_K,(n),0,1), BPF_STMT(BPF_RET|BPF_K,SECCOMP_RET_TRACE)
        MATCH(SYS_adjtimex),MATCH(SYS_clock_adjtime),
        MATCH(SYS_clock_settime),MATCH(SYS_settimeofday),
        BPF_STMT(BPF_RET|BPF_K,SECCOMP_RET_ALLOW)
    };
    struct sock_fprog program={sizeof rules/sizeof rules[0],rules};
    if(prctl(PR_SET_NO_NEW_PRIVS,1,0,0,0) || ptrace(PTRACE_TRACEME,0,NULL,NULL))_exit(90);
    raise(SIGSTOP);
    if(prctl(PR_SET_SECCOMP,SECCOMP_MODE_FILTER,&program))_exit(91);
}
static unsigned writes,base_writes;
static ino_t consumed;
static void check_spent(void){
    char content[32];
    struct stat s;
    CHECK(!lstat(ROOT "spent",&s)&&S_ISREG(s.st_mode)&&s.st_uid==0&&s.st_nlink==1&&
        (s.st_mode&07777)==0600&&s.st_size==8&&readbuf(ROOT "spent",content,sizeof content)
        &&!strcmp(content,"claimed\n"));
    if(!consumed)consumed=s.st_ino;
    CHECK(consumed==s.st_ino);
}
static int writer(const char *action,int kill_after){
    int status;
    printf("RUN %s\n",action);
    pid_t p=fork();CHECK(p>=0);
    if(!p){
        child_trace();
        execl("/writer","writer",action,NULL);_exit(92);
    }
    CHECK(waitpid(p,&status,0)==p&&WIFSTOPPED(status)&&WSTOPSIG(status)==SIGSTOP);
    CHECK(!ptrace(PTRACE_SETOPTIONS,p,NULL,PTRACE_O_TRACESECCOMP|PTRACE_O_EXITKILL|PTRACE_O_TRACESYSGOOD|PTRACE_O_TRACEEXEC));
    int execs=0,kill_sent=0;
    for(;;){
        CHECK(!ptrace(PTRACE_CONT,p,NULL,NULL));
        CHECK(waitpid(p,&status,0)==p);
        if(WIFEXITED(status)||WIFSIGNALED(status))break;
        CHECK(WIFSTOPPED(status)&&WSTOPSIG(status)==SIGTRAP);
        if((status>>16)==PTRACE_EVENT_EXEC){CHECK(++execs==1);continue;}
        CHECK((status>>16)==PTRACE_EVENT_SECCOMP&&execs==1);
        struct user_regs_struct r;
        CHECK(!ptrace(PTRACE_GETREGS,p,NULL,&r));
        CHECK(r.orig_rax==SYS_adjtimex || (r.orig_rax==SYS_clock_adjtime&&r.rdi==CLOCK_REALTIME));
        struct timex tx,expected={0};
        struct iovec here={&tx,sizeof tx},there={(void *)(r.orig_rax==SYS_adjtimex?r.rdi:r.rsi),sizeof tx};
        CHECK(process_vm_readv(p,&here,1,&there,1,0)==sizeof tx);
        if(!tx.modes||tx.modes==ADJ_OFFSET_SS_READ)continue;
        if(!strcmp(action,"baseline")){
            expected.modes=ADJ_NANO;
            CHECK(!base_writes&&!writes&&!memcmp(&tx,&expected,sizeof tx));
            base_writes++;continue;
        }
        CHECK(!strcmp(action,"restore")||!strcmp(action,"badread"));
        CHECK(base_writes==1 && !writes);
        check_spent();
        expected.modes=0x6016;expected.tick=10000;expected.status=STA_UNSYNC;expected.maxerror=16000000;
        CHECK(!memcmp(&tx,&expected,sizeof tx));
        continuous();writes++;
        CHECK(!ptrace(PTRACE_SYSCALL,p,NULL,NULL));
        CHECK(waitpid(p,&status,0)==p&&WIFSTOPPED(status)&&WSTOPSIG(status)==(SIGTRAP|0x80));
        CHECK(!ptrace(PTRACE_GETREGS,p,NULL,&r));
        CHECK(r.rax==TIME_ERROR);
        if(kill_after){
            CHECK(!kill(p,SIGKILL));
            CHECK(waitpid(p,&status,0)==p&&WIFSIGNALED(status)&&WTERMSIG(status)==SIGKILL);
            kill_sent=1;
        }
        puts("TRACE claim_before_effect=1 exact_bytes=1 modes=0x6016 effects=1");
        if(kill_sent)break;
    }
    continuous();
    CHECK(execs==1);
    if(kill_sent){puts("TRACE lost_ack=1");return 137;}
    CHECK(WIFEXITED(status));
    return WEXITSTATUS(status);
}
