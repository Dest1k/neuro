/* No guest operations are compiled into this executable. */
static bool cmd(const char *in) {
    char buf[128];
    REQ(strlen(in)<sizeof(buf));
    strcpy(buf,in);
    return command(buf);
}
int main(void) {
    REQ(marker("TCG_ONLY\n") && marker("TCG_ONLY") && !marker("TCG_ONLYX"));
    REQ(cmd("a sol_isolate2=tcg-only x=1\n"));
    REQ(!cmd("sol_isolate2=tcg-only sol_isolate2=tcg-only"));
    REQ(!cmd("quiet sol_isolate2=kvm") && !cmd("xsol_isolate2=tcg-only"));
    REQ(!cmd("sol_isolate2=tcg-onlyX"));
    REQ(tcg(0x80000000U,"TCGTCGTCGTCG","QEMU\n"));
    REQ(!tcg(0,"TCGTCGTCGTCG","QEMU\n"));
    REQ(!tcg(0x80000000U,"KVMKVMKVMKVM","QEMU\n"));
    REQ(!tcg(0x80000000U,"TCGTCGTCGTCG","other"));
    puts("PASS isolated marker, cmdline, vendor");
    Rate base={10000,-8*SCALE};
    Reading a={base,{MS,MS,MS,NS+MS,100},5,0x40,0,0,16000000};
    Reading b={base,{2*MS,2*MS,2*MS,NS+2*MS,100},5,0x40,0,0,16000000};
    REQ(decide(base,a,b)==0);
    for (int s=-1;s<=1;s+=2) {
        Rate low={10000+s,6553*s},high_rate={10000+s,6554*s};
        Rate edge={10000+21*s,s*SCALE/4},outside={edge.tick,edge.freq+s};
        a.rate=b.rate=low;
        REQ(decide(base,a,b)==-1);
        a.rate=b.rate=high_rate;
        REQ(decide(base,a,b)==1);
        a.rate=b.rate=edge;
        REQ(decide(base,a,b)==1);
        a.rate=b.rate=outside;
        REQ(decide(base,a,b)==-1);
        a.rate=b.rate=(Rate){10000+s*19,s*25*SCALE};
        REQ(decide(base,a,b)==1 && ppm16(a.rate)==s*1925*SCALE);
        struct timex tx=rate_only(base);
        REQ(tx.modes==0x4002 && tx.freq==base.freq && tx.tick==base.tick);
        REQ(!tx.time.tv_sec && !tx.time.tv_usec && !tx.status && !tx.offset
            && !tx.maxerror && !tx.esterror && !tx.constant);
    }
    puts("PASS exact base, +/- low/high bounds and rate-only fields");
    a.rate=b.rate=base;
    for (int flag=1;flag<=0x800;flag*=2) {
        if (!(flag&FORBIDDEN)) continue;
        Reading x=b; x.flags|=flag;
        REQ(decide(base,a,x)==-1);
    }
    for (int i=1;i<=4;i++) {
        Reading x=b; x.state=i;
        REQ(decide(base,a,x)==-1);
    }
    Reading x=b; x.queued=1; REQ(decide(base,a,x)==-1);
    x=b; x.offset=-1; REQ(decide(base,a,x)==-1);
    x=b; x.t.boot+=MS; REQ(decide(base,a,x)==-1);
    x=b; x.t.wall+=3*MS; REQ(decide(base,a,x)==-1);
    x=b; x.t.raw+=2*MS; REQ(decide(base,a,x)==-1);
    x=b; x.t.spread=MS/2; REQ(decide(base,a,x)==-1);
    x=b; x.rate.freq++; REQ(decide(base,a,x)==-1);
    x=b; x.t=(Stamp){TTL+MS,TTL+MS,TTL+MS,NS+TTL+MS,100};
    REQ(decide(base,a,x)==-1);
    Reading edge=b; edge.flags=0; edge.state=TIME_OK; edge.maxerr=1500000;
    a.flags=STA_UNSYNC|STA_NANO;
    REQ(known(a,edge));
    struct timex tx=invalidate(a,edge,1);
    REQ(tx.modes==0x6016 && tx.maxerror==16000000 && tx.status==STA_UNSYNC);
    REQ(!tx.offset && !tx.time.tv_sec && !tx.time.tv_usec && !tx.esterror);
    tx=invalidate(a,edge,0);
    REQ(tx.modes==0x2014 && !tx.tick && !tx.freq);
    edge.flags=STA_PLL; REQ(!known(a,edge));
    edge.flags=STA_INS; REQ(!known(a,edge));
    edge.flags=STA_UNSYNC; REQ(!known(a,edge));
    edge.flags=0; edge.queued=1; REQ(!known(a,edge));
    edge.queued=0; a.maxerr=1500000; REQ(!known(a,edge));
    puts("PASS quarantine masks, no phase request, ambiguity refusal");
    puts("PASS clock discontinuities, TTL, writer changes, flags and both queues");
    return 0;
}
