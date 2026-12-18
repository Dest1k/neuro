// SPDX-License-Identifier: MIT
// One Linux CPU client of the stock run_miner. Only the arithmetic result is synthetic.
#include "fixture.hpp"
#include <array>
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <unistd.h>

namespace {
using I=std::int64_t;
using namespace std::chrono;
using Clock=steady_clock;
using Prof=AttemptProfile;
constexpr unsigned length=26, frames=4;
constexpr char scope[]="GAPEMPTY1-test-only";
constexpr char jobid[]="controlled";
static_assert(length+1<64 && Clock::is_steady);
I ns(Clock::time_point t=Clock::now()) {return duration_cast<nanoseconds>(t.time_since_epoch()).count();}
void check(bool good,const char* why) {
    if (!good) { std::cerr<<"FAIL "<<why<<std::endl; std::_Exit(2); }
}
struct Message {
    char text[100]{};
    I before{},after{};
};
// One owner, one pipe. The grant hands the next write to the callback.
// The controller resumes writing only after the actual NDRAIN2 for that HOLD.
struct Owner {
    int fd[2];
    std::array<Message,frames> messages{};
    std::atomic<unsigned> next{1};
    Owner(){check(pipe(fd)==0,"pipe");}
    ~Owner(){close(fd[0]); close(fd[1]);}
    void publish(unsigned seq,int value) {
        check(seq>=1 && seq<=frames && next.fetch_add(1)==seq,"publication order");
        auto& m=messages[seq-1];
        const auto ms=duration_cast<milliseconds>(system_clock::now().time_since_epoch()).count();
        const int size=std::snprintf(m.text,sizeof m.text,"NIF1 %lld %u %d %d\n",
                                     static_cast<long long>(ms),seq,value,int(seq==1));
        check(size>0 && size<int(sizeof m.text),"command");
        m.before=ns();
        const auto n=::write(fd[1],m.text,size);
        m.after=ns();
        check(n==size,"write");
    }
};

struct Event {
    char line[256]{};
    I flushed{},deadline{},read_ns{};
    decltype(Prof::stamps) stamps{};
    std::uint64_t attempts{},cancelled{},tiles{},profile_attempts{};
    I done{};
    unsigned entries{},misses{};
};
// Only the original run_miner threads. The test scripts the next command in
// the event sink or the final callback. One grant in the entire process.
struct Capture final: std::streambuf {
    EngineStats& stats; Prof& profile; Owner& owner;
    std::atomic<bool>& stop;
    InferenceGate* gate=nullptr;
    std::array<Event,frames> records{};
    unsigned written=0,entries=0;
    Capture(EngineStats& s,Prof& p,Owner& o,std::atomic<bool>& b)
        :stats(s),profile(p),owner(o),stop(b) { reset(); }
    void reset() {
        if(written<frames) {
            auto* p=records[written].line;
            setp(p,p+sizeof(records[written].line)-1);
        } else setp(nullptr,nullptr);
    }
    int sync() override {
        check(written<frames && pptr()>pbase() && pptr()[-1]=='\n',"flush framing");
        auto& x=records[written];
        *pptr()=0;
        x.flushed=ns();
        x.deadline=ns(gate->control_deadline(Clock::time_point::max()));
        x.stamps=profile.stamps;
        x.read_ns=profile.read_ns;
        x.profile_attempts=profile.attempts;
        x.attempts=stats.attempts.load();
        x.tiles=stats.tiles.load();
        x.cancelled=stats.cancelled.load();
        x.done=ns(profile.pending.done);
        x.entries=entries;
        x.misses=stats.misses.load();
        ++written;
        reset();
        const char* expected[]={"NDRAIN2 1 ","NRESUME1 2 ","NDRAIN2 3 ","NDRAIN2 4 "};
        check(std::strncmp(x.line,expected[written-1],std::strlen(expected[written-1]))==0,"wire order");
        if (written==1) owner.publish(2,1000);
        if (written>=3) {
            check(entries==length && x.attempts==length && x.profile_attempts==length &&
                  x.misses==length && x.tiles==61440*length,"early drain");
            if(written==3) owner.publish(4,0);
            else stop.store(true);
        }
        return 0;
    }
};
struct Point {
    unsigned index{},rows{};
    I when{},poll{},prior{},read_ns{};
    decltype(Prof::stamps) stamps{};
};
void exercise(const fs::path& path,const std::string& gen) {
    check(fs::is_regular_file(path) && !fs::exists(path.string()+".copy"),"fresh ledger required");
    auto msg=notify(jobid,miss_target());
    ScriptPool pool;
    pool.push(msg);
    Coordinator coordinator;
    MinerLedger ledger(path,scope);
    EngineStats stats;
    Prof profile;
    Owner owner;
    std::atomic<bool> stop{false};
    Capture capture(stats,profile,owner,stop);
    std::ostream output(&capture);
    InferenceGate gate({},stats.inference_duty,nullptr,&output,owner.fd[0],&stats.tiles,gen);
    capture.gate=&gate;
    auto opt=options();
    opt.shape={1536,5120};
    opt.defer_a_noise=opt.reserve_group=true;
    opt.max_attempts=length+2;
    opt.gate=&gate;
    opt.timing=&profile;
    check(!opt.scan_batch && neuro::fullk::tile_count(opt.shape)==61440,"geometry");
    std::array<Point,length> calls{};
    Compute one=[&](const neuro::fullk::Input& x) {
        const auto entered=ns();
        check(capture.entries<length && owner.next==3,"unexpected compute");
        auto& call=calls[capture.entries++];
        call.when=entered;
        call.poll=ns(gate.control_deadline(Clock::time_point::max()));
        call.prior=ns(profile.pending.done);
        call.read_ns=profile.read_ns;
        call.stamps=profile.stamps;
        call.index=x.signal_attempt;
        call.rows=x.signal_rows.size();
        check(call.index==capture.entries-1 && call.rows==capture.entries &&
              neuro::fullk::compact_panel(x.shape) && x.device_fuse_a && x.device_jackpot,
              "controlled compact");
        auto result=miss_result(x);
        if (capture.entries==length) owner.publish(3,0);
        return result;
    };
    owner.publish(1,0);
    run_miner(coordinator,ledger,pool,one,opt,stop,stats);
    check(capture.written==frames && owner.next==frames+1 && ledger.healthy(),"incomplete trace");
    check(stats.jobs==1 && stats.connections==1 && stats.inference_duty==0 && !stats.fatal &&
        !stats.errors && !stats.found && !stats.stale && !stats.submits && !stats.accepted &&
        !stats.rejected && !stats.unknown && !stats.unmatched_responses && !stats.duplicates &&
        !profile.overflow && profile.hits.empty() && pool.count_method("mining.submit")==0
        && pool.count_method("mining.authorize")==1 && stats.misses==length && stats.attempts==length
        && profile.attempts==length && stats.tiles==length*61440 && stats.cancelled<=1,"unexpected work");
    auto job=parse_message(msg).job;
    job.shape=opt.shape;
    const auto restart=path.string()+".copy";
    fs::copy_file(path,restart);
    const auto next=MinerLedger(restart,scope).claim(job);
    check(next.series==1 && next.index==length+stats.cancelled,"reopen");
    std::cout<<"group "<<gen<<' '<<length<<'\n';
    for (unsigned i=0;i<frames;++i) {
        const auto& m=owner.messages[i];
        const auto& x=capture.records[i];
        std::cout<<"write "<<m.before<<' '<<m.after<<' '<<m.text<<x.line
                 <<"at_flush "<<x.flushed<<' '<<x.deadline<<' '<<x.read_ns<<' '<<x.attempts
                 <<' '<<x.cancelled<<' '<<x.tiles<<' '<<x.profile_attempts<<' '<<x.entries<<' '<<x.misses<<' '<<x.done;
        for(auto t:x.stamps) std::cout<<' '<<ns(t);
        std::cout<<'\n';
    }
    for (auto& m:calls) {
        std::cout<<"call "<<m.index<<' '<<m.rows<<' '<<m.when<<' '<<m.poll<<' '<<m.prior<<' '<<m.read_ns;
        for (auto t:m.stamps) std::cout<<' '<<ns(t);
        std::cout<<'\n';
    }
    std::cout<<"final "<<ledger.report_json()<<'\n'
             <<"stats "<<capture.entries<<' '<<profile.attempts<<' '<<stats.attempts<<' '<<stats.misses
             <<' '<<stats.cancelled<<' '<<stats.tiles<<' '<<stats.inference_duty<<' '<<stats.errors<<' '
             <<stats.fatal<<' '<<stats.found<<' '<<stats.submits<<' '<<stats.unknown<<'\n'
             <<"restart "<<next.series<<' '<<next.index<<'\n';
}
}
int main(int argc,char** argv) {
    alarm(9);
    check(argc==3 || argc==4,"arguments");
    if(argc==3 && std::string(argv[1])=="init") {
        check(!fs::exists(argv[2]),"template exists");
        MinerLedger seed(argv[2],scope);
        check(seed.healthy() && seed.connection()==0,"template");
        std::cout<<seed.report_json()<<'\n';
    } else {
        check(argc==4 && std::string(argv[1])=="run","usage");
        exercise(argv[2],argv[3]);
    }
    return std::cout?0:1;
}
