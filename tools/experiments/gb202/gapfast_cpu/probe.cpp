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
constexpr unsigned warm=3,measured=9,rounds=warm+measured;
constexpr unsigned frames=1+3*rounds,limit=48;
constexpr char scope[]="GAPFAST1-test-only";
constexpr char jobid[]="controlled";
static_assert(2*rounds<limit && limit<64 && Clock::is_steady);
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
    I validate(unsigned seq,const std::string& gen) const {
        std::istringstream in(line);
        std::string tag,id,tail;
        unsigned n;
        I seen,a,s,d,ack,total;
        check(bool(in>>tag>>n>>seen>>a>>s>>d>>ack>>total>>id) && tag=="NDRAIN2"
              && n==seq && id==gen && !(in>>tail) && ack<=flushed,"drain identity");
        return ack;
    }
};
// Capture marks on the actual issuer in the output flush. No dynamic logging,
// reader of NIF1, or extra notification on the NRESUME1 -> next poll path.
struct Capture final: std::streambuf {
    EngineStats& stats;
    Prof& profile;
    InferenceGate* gate=nullptr;
    std::array<Event,frames> records{};
    unsigned written=0,announced=0;
    std::mutex mu;
    std::condition_variable cv;
    Capture(EngineStats& s,Prof& p):stats(s),profile(p) { reset(); }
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
        ++written;
        reset();
        if (std::strncmp(x.line,"NDRAIN2 ",8)==0) {
            { std::lock_guard<std::mutex> lock(mu); announced=written; }
            cv.notify_one();
        } else check(std::strncmp(x.line,"NRESUME1 ",9)==0,"unexpected wire data");
        return 0;
    }
    I receive(unsigned seq,const std::string& gen) {
        std::unique_lock<std::mutex> lock(mu);
        check(cv.wait_for(lock,seconds(2),[&]{return announced>=seq;}) && announced==seq,"missing drain");
        return records[seq-1].validate(seq,gen);
    }
};
struct Entry {
    I when{},poll{};
    unsigned grant{},attempt{},rows{};
};
void exercise(const fs::path& path,const std::string& gen,int block) {
    check(fs::is_regular_file(path) && !fs::exists(path.string()+".copy"),"fresh ledger required");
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
    check(!opt.scan_batch && neuro::fullk::tile_count(opt.shape)==61440,"geometry");
    std::atomic<bool> stop{false};
    std::atomic<unsigned> armed{0};
    std::array<Entry,limit> calls{};
    std::array<std::string,rounds> settled{};
    unsigned count=0;
    Compute one=[&](const neuro::fullk::Input& x) {
        const auto entered=ns();
        check(count<limit,"callback bound");
        auto& call=calls[count++];
        call.when=entered;
        call.poll=ns(gate.control_deadline(Clock::time_point::max()));
        call.grant=armed.exchange(0);
        call.attempt=x.signal_attempt;
        call.rows=x.signal_rows.size();
        check(neuro::fullk::compact_panel(x.shape) && x.device_fuse_a && x.device_jackpot,
              "controlled compact");
        auto result=miss_result(x);
        // Every entry is recorded, including an unexpected one with no new grant.
        // No sleep, wait, clock target, file, hash or ledger read after this write.
        if (call.grant) owner.publish(call.grant+1,0);
        return result;
    };
    owner.publish(1,0);
    std::thread worker([&] {run_miner(coordinator,ledger,pool,one,opt,stop,stats);});
    I ack=capture.receive(1,gen);
    const auto ttl=Clock::now()+seconds(2);
    while ((stats.jobs!=1 || stats.inference_duty!=0) && !stats.fatal && Clock::now()<ttl)
        std::this_thread::sleep_for(1ms);
    check(stats.jobs==1 && stats.inference_duty==0 && !stats.attempts && !stats.fatal,"start paused");
    for (unsigned i=0;i<rounds;++i) {
        const unsigned seq=3*i+2;
        // Only the controller, between cycles, selects release phase.
        const auto phase=microseconds(400+800*((i+block)%3));
        std::this_thread::sleep_until(Clock::time_point(nanoseconds(ack))+phase);
        check(armed.exchange(seq)==0,"grant overlap");
        owner.publish(seq,1000);
        capture.receive(seq+1,gen);
        check(!armed.load(),"no callback for grant");
        // Renewal is a second, independent snapshot. A cancellation can still
        // be settling when the original ACK is flushed from admit_prepared.
        owner.publish(seq+2,0);
        ack=capture.receive(seq+2,gen);
        settled[i]=ledger.report_json();
    }
    stop.store(true);
    pool.wake_receive();
    worker.join();
    check(capture.written==frames && owner.next==frames+1 && ledger.healthy(),"incomplete trace");
    check(stats.jobs==1 && stats.connections==1 && stats.inference_duty==0 && !stats.fatal &&
        !stats.errors && !stats.found && !stats.stale && !stats.submits && !stats.accepted &&
        !stats.rejected && !stats.unknown && !stats.unmatched_responses && !stats.duplicates &&
        !profile.overflow && profile.hits.empty() && pool.count_method("mining.submit")==0
        && pool.count_method("mining.authorize")==1,"unexpected work");
    auto job=parse_message(msg).job;
    job.shape=opt.shape;
    const auto restart=path.string()+".copy";
    const auto torn=path.string()+".torn";
    fs::copy_file(path,restart);
    const auto next=MinerLedger(restart,scope).claim(job);
    fs::copy_file(path,torn);
    fs::resize_file(torn,fs::file_size(torn)-1);
    bool rejected=false;
    try {MinerLedger invalid(torn,scope);}
    catch (const std::runtime_error& ex) {rejected=std::string(ex.what()).find("torn record")!=std::string::npos;}
    check(rejected,"torn ledger not rejected");
    std::cout<<"group "<<block<<' '<<gen<<' '<<warm<<' '<<measured<<'\n';
    for (unsigned i=0;i<frames;++i) {
        const auto& m=owner.messages[i];
        const auto& x=capture.records[i];
        std::cout<<"write "<<m.before<<' '<<m.after<<' '<<m.text<<x.line
                 <<"at_flush "<<x.flushed<<' '<<x.deadline<<' '<<x.read_ns<<' '<<x.attempts
                 <<' '<<x.cancelled<<' '<<x.tiles<<' '<<x.profile_attempts;
        for (auto at:x.stamps) {
            if (at==Clock::time_point{}) std::cout<<" -";
            else std::cout<<' '<<ns(at);
        }
        std::cout<<'\n';
    }
    for (unsigned i=0;i<count;++i) {
        const auto& c=calls[i];
        std::cout<<"entry "<<i<<' '<<c.grant<<' '<<c.when<<' '<<c.attempt<<' '<<c.rows<<' '<<c.poll<<'\n';
    }
    for (auto& s:settled) std::cout<<"settled "<<s<<'\n';
    std::cout<<"final "<<ledger.report_json()<<'\n'
             <<"stats "<<count<<' '<<profile.attempts<<' '<<stats.attempts<<' '<<stats.misses
             <<' '<<stats.cancelled<<' '<<stats.tiles<<' '<<stats.inference_duty<<' '<<stats.errors<<' '
             <<stats.fatal<<' '<<stats.found<<' '<<stats.submits<<' '<<stats.unknown<<'\n'
             <<"restart "<<next.series<<' '<<next.index<<' '<<rejected<<'\n';
}
}
int main(int argc,char** argv) {
    alarm(9);
    check(argc==3 || argc==5,"arguments");
    if(argc==3 && std::string(argv[1])=="init") {
        check(!fs::exists(argv[2]),"template exists");
        MinerLedger seed(argv[2],scope);
        check(seed.healthy() && seed.connection()==0,"template");
        std::cout<<seed.report_json()<<'\n';
    } else {
        check(argc==5 && std::string(argv[1])=="run","usage");
        exercise(argv[2],argv[3],std::stoi(argv[4]));
    }
    return std::cout?0:1;
}
