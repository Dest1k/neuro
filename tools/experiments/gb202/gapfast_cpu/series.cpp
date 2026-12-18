// SPDX-License-Identifier: MIT
// Same fixture, now give one grant to a burst. Only its last callback writes HOLD.
// This detects the extra control cost on calls *without* pending commands and
// checks that NRESUME1 describes the first completion, NDRAIN2 the last.
#define main fast_single_fixture_main
#include "probe.cpp"
#undef main

int main(int argc,char** argv) {
    alarm(9);
    check(argc==3,"series arguments");
    const fs::path path=argv[1];
    const std::string gen=argv[2];
    check(fs::is_regular_file(path),"new isolated copy required");
    auto msg=notify(jobid,miss_target());
    ScriptPool pool;
    pool.push(msg);
    Coordinator coordinator;
    MinerLedger ledger(path,scope);
    EngineStats stats;
    Prof profile;
    Owner owner;
    Capture capture(stats,profile);
    std::ostream output(&capture);
    InferenceGate gate({},stats.inference_duty,nullptr,&output,owner.fd[0],&stats.tiles,gen);
    capture.gate=&gate;
    auto opt=options();
    opt.shape={1536,5120};
    opt.defer_a_noise=opt.reserve_group=true;
    opt.max_attempts=limit;
    opt.gate=&gate;
    opt.timing=&profile;
    std::atomic<bool> stop{false};
    struct Point {
        unsigned index{},number{},grant{};
        I when{},poll{},prior{};
        decltype(Prof::stamps) stamps{};
    };
    constexpr unsigned burst=18;
    std::array<Point,limit> calls{};
    std::atomic<unsigned> current{0};
    unsigned count=0;
    Compute one=[&](const neuro::fullk::Input& x) {
        const auto now=ns();
        check(count<limit,"burst limit");
        auto& m=calls[count];
        m.index=x.signal_attempt;
        m.when=now;
        m.prior=ns(profile.pending.done);
        m.stamps=profile.stamps;
        m.poll=ns(gate.control_deadline(Clock::time_point::max()));
        m.number=count++;
        m.grant=current.load();
        check(x.signal_rows.size()==m.index+1 && neuro::fullk::compact_panel(x.shape),"burst index");
        auto result=miss_result(x);
        if (count%burst==0 && m.grant) {
            current.store(0);
            owner.publish(m.grant+1,0);
        }
        return result;
    };
    owner.publish(1,0);
    std::thread worker([&] {run_miner(coordinator,ledger,pool,one,opt,stop,stats);});
    capture.receive(1,gen);
    const auto ttl=Clock::now()+seconds(2);
    while(stats.jobs!=1 && !stats.fatal && Clock::now()<ttl) std::this_thread::sleep_for(1ms);
    check(stats.jobs==1 && !stats.fatal && !stats.attempts,"ready");
    for (unsigned seq:{2u,5u}) {
        current.store(seq);
        owner.publish(seq,1000);
        capture.receive(seq+1,gen);
        owner.publish(seq+2,0);
        capture.receive(seq+2,gen);
    }
    stop.store(true);
    pool.wake_receive();
    worker.join();
    check(capture.written==7 && count==2*burst && ledger.healthy() && profile.attempts==count
        && stats.misses==count && stats.attempts==count && stats.tiles==count*61440
        && !stats.errors && !stats.fatal && !stats.found && !stats.submits && !stats.unknown
        && stats.jobs==1 && stats.connections==1 && stats.inference_duty==0,"burst accounting");
    const auto copy=path.string()+".copy";
    fs::copy_file(path,copy);
    auto job=parse_message(msg).job;
    job.shape=opt.shape;
    auto plan=MinerLedger(copy,scope).claim(job);
    check(plan.series==1 && plan.index==count+stats.cancelled,"burst reopen");
    for (unsigned i=0;i<7;++i) {
        const auto& m=owner.messages[i];
        std::cout<<"write "<<m.before<<' '<<m.after<<' '<<m.text<<capture.records[i].line;
    }
    for (unsigned i=0;i<count;++i) {
        const auto& m=calls[i];
        std::cout<<"call "<<m.number<<' '<<m.grant<<' '<<m.index<<' '<<m.when<<' '<<m.poll<<' '<<m.prior;
        for(auto j:{Prof::start,Prof::granted,Prof::reserved,Prof::ready,Prof::submitted})
            std::cout<<' '<<ns(m.stamps[j]);
        std::cout<<'\n';
    }
    std::cout<<"restart "<<plan.series<<' '<<plan.index<<' '<<stats.cancelled<<' '<<stats.tiles<<'\n';
    return std::cout?0:1;
}
