/* This exact capability-free child cannot change time or send commands. */
static int sealed_reporter(const char *p){
    char path[128],actual[4096],ticket[64],wanted[64];
    struct stat expected,exe;
    snprintf(wanted,sizeof wanted,"%s\n",p);
    if(!readbuf(ROOT "receipt-pid",ticket,sizeof ticket)||strcmp(ticket,wanted))return 0;
    snprintf(path,sizeof path,"/proc/%s/exe",p);
    if(!linkis(path,"/reporter")||lstat("/reporter",&expected)||stat(path,&exe)||
       !S_ISREG(expected.st_mode)||expected.st_uid||(expected.st_mode&07777)!=0755||
       expected.st_dev!=exe.st_dev||expected.st_ino!=exe.st_ino)return 0;
    snprintf(path,sizeof path,"/proc/%s/cgroup",p);
    if(!readbuf(path,actual,sizeof actual)||strcmp(actual,"0::/system.slice/isolate2-test.service\n"))return 0;
    snprintf(path,sizeof path,"/proc/%s/status",p);
    if(!readbuf(path,actual,sizeof actual))return 0;
    const char *checks[]={
        "\nThreads:\t1\n","\nNoNewPrivs:\t1\n","\nSeccomp:\t2\n",
        "\nUid:\t65534\t65534\t65534\t65534\n","\nGid:\t65534\t65534\t65534\t65534\n",
        "\nCapBnd:\t0000000000000000\n","\nCapPrm:\t0000000000000000\n",
        "\nCapEff:\t0000000000000000\n","\nCapInh:\t0000000000000000\n","\nCapAmb:\t0000000000000000\n"
    };
    for(unsigned i=0;i<sizeof checks/sizeof checks[0];++i)if(!strstr(actual,checks[i]))return 0;
    int parent=0;char *line=strstr(actual,"\nPPid:");
    if(!line||sscanf(line,"\nPPid: %d",&parent)!=1||parent<=1)return 0;
    snprintf(path,sizeof path,"/proc/%d/exe",parent);
    return linkis(path,"/supervisor")&&(parent==getppid()||parent==getpid());
}
