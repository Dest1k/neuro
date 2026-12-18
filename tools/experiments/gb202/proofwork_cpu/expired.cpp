// SPDX-License-Identifier: MIT
// One deliberate lapse of the positive grant during proof, then a positive
// renewal without an intervening HOLD. Compare with renewal before expiry.
#define main proofwork_fixture_main
#include "probe.cpp"
#undef main
int main(int argc,char** argv){
    alarm(12);
    check(argc==4,"usage");
    const bool lapse=std::string(argv[3])=="lapse";
    check(lapse || std::string(argv[3])=="continuous","renewal mode");
    const fs::path path=argv[1];
    const std::string gen=argv[2];
    Trial t;
    t.configure("expired_grant",0,1);
    test=&t;
    t.pool.acknowledge_submits(SubmitBurst::normal);
    Coordinator coordinator;
    MinerLedger ledger(path,scope);
    Capture capture;
    std::ostream output(&capture);
    InferenceGate gate({},t.stats.inference_duty,drop,&output,t.tap[0],&t.stats.tiles,gen);
    auto opt=options();
    opt.gate=&gate; opt.proof_worker=true; opt.timing=&t.timing;
    opt.reserve_group=opt.defer_a_noise=true; opt.max_attempts=4; opt.result_queue_cap=1;
    std::atomic<bool> issued{false};
    const Compute compute=[&](const neuro::fullk::Input& x){
        const auto start=ns();
        int i=t.calls++;
        check(i<2 && x.signal_attempt==unsigned(i),"extra entry");
        auto& r=t.rec[i];
        r.issuer=tid(); r.when=start;
        if(i==1)until([&]{return issued.load();},"no final hold");
        auto out=hit(x);
        r.done=ns();
        return out;
    };
    t.send(t.frame(1,0,true));
    std::thread engine([&]{run_miner(coordinator,ledger,t.pool,compute,opt,t.stop,t.stats);});
    until([&]{return t.output==1 && t.stats.inference_duty==0;},"trim");
    const auto job=notify("proof",easy_target());
    t.pool.push(job);
    until([&]{return t.stats.jobs==1;},"job");
    const auto start=ns();
    t.send(t.frame(2,1000,false));
    {
        std::unique_lock<std::mutex> lock(t.mu);
        check(t.cv.wait_for(lock,seconds(5),[&]{return t.entered;}),"no proof");
    }
    if(lapse)until([&]{return t.dropped.load()>0;},"positive TTL did not expire while processing proof");
    const auto next=ns();
    check(t.calls==1 && t.output==1 && !t.stats.tiles && !t.stats.submits &&
          t.releases==int(lapse) && (!lapse || t.dropped-start>348000000),"early release or credit");
    t.send(t.frame(3,1000,false));
    until([&]{return t.pending()==0;},"new grant not consumed");
    check(t.calls==1 && t.output==1 && !t.stats.attempts,"second launch while checking");
    t.release();
    until([&]{return t.calls==2;},"second grant");
    const auto hold=ns();
    t.send(t.frame(4,0,false));
    issued=true;
    until([&]{return t.stats.accepted==2 && t.stats.inference_duty==0;},"second credit or drain");
    t.stop=true;
    t.pool.wake_receive();
    engine.join();
    test=nullptr;
    auto& a=t.rec[0];auto& b=t.rec[1];
    check(t.stats.tiles==256 && t.stats.attempts==2 && t.stats.found==2 && t.stats.submits==2 &&
          t.stats.accepted==2 && !t.stats.unknown && !t.stats.cancelled && !t.stats.errors && !t.stats.fatal &&
          t.pool.count_method("mining.submit")==2 && t.timing.hits.size()==2 && t.releases==int(lapse),"accounting");
    check(a.issuer==b.issuer && a.issuer!=a.verifier && a.verifier==b.verifier && a.builder==b.verifier &&
          b.builder==b.verifier && !a.verdict && !b.verdict && a.proof!=b.proof,"proof ownership");
    check(a.lease<=next && (!lapse || (a.lease<=t.dropped && t.dropped<=next)) &&
          next<t.opened && t.opened<=a.verify_in &&
          a.verify_out<=b.when && b.when<=hold && hold<=b.lease && b.lease<=t.read_renewal,"timing");
    std::cout<<t.commands.str()<<"stamps "<<start<<' '<<t.dropped<<' '<<next<<' '<<t.opened<<' '<<a.verify_out
             <<' '<<b.when<<' '<<hold<<' '<<b.verify_out<<'\n';
    for(int i=0;i<t.output;++i)std::cout<<t.events[i].line;
    check(t.output==3+int(lapse) && t.events[0].line.rfind("NDRAIN2 1 ",0)==0 &&
          t.events[1].line.rfind("NRESUME1 2 ",0)==0,"wire");
    const auto ack=t.events[t.output-1].line;
    auto first=ns(t.timing.hits[0].done),second=ns(t.timing.hits[1].done);
    if(lapse){
        std::istringstream in(t.events[2].line);
        std::string tag,m;
        I seq,done,admit,prior;
        check((in>>tag>>seq>>done>>admit>>prior) && !(in>>m) && tag=="NRESUME1" && seq==3 &&
              done==second && prior==first && a.verify_out<=admit && admit<=b.when,"wrong resume");
    }
    std::istringstream in(ack);
    std::string tag,id,m;
    I seq,seen,admit,submit,done,stamp,total;
    check((in>>tag>>seq>>seen>>admit>>submit>>done>>stamp>>total>>id) && !(in>>m) && id==gen &&
          tag=="NDRAIN2" && seq==4 && total==256 && done==second && t.read_renewal<=seen &&
          seen<=stamp && b.verify_out<=stamp,"bad snapshot");
    auto copy=path.string()+".copy";
    fs::copy_file(path,copy);
    MinerLedger reopened(copy,scope);
    auto parsed=parse_message(job).job;parsed.shape=opt.shape;
    check(reopened.claim(parsed).index==2 && report_field(reopened.report_json(),"proof","uncertain")==0,
          "reopen");
    std::cout<<"resume3 "<<lapse<<" attempts 2 accepted 2 next 2 uncertain 0\n"<<std::flush;
    return 0;
}
