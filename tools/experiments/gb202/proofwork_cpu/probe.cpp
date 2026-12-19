// SPDX-License-Identifier: MIT
// Linux CPU only. Link wrappers observe stock calls, never supply a positive
// result. The test controller (main) is the sole writer of the anonymous pipe.
#include "fixture.hpp"
#include <cp_proof.h>
#include <array>
#include <cstring>
#include <cstdlib>
#include <chrono>
#include <sys/ioctl.h>
#include <sys/syscall.h>
#include <unistd.h>

namespace {
using namespace std::chrono;
using I=std::int64_t;
using Clock=steady_clock;
constexpr char scope[]="PROOFWORK1-closed";
I ns(Clock::time_point t=Clock::now()){return duration_cast<nanoseconds>(t.time_since_epoch()).count();}
int tid(){return static_cast<int>(syscall(SYS_gettid));}
void check(bool good,const char* why){
    if (!good) { std::cerr<<"FAIL "<<why<<std::endl; std::_Exit(2); }
}
template<class F> void until(F ok,const char* why) {
    auto limit=Clock::now()+seconds(5);
    while (!ok() && Clock::now()<limit) std::this_thread::sleep_for(microseconds(100));
    check(ok(),why);
}
struct Record {
    I when{},done{},lease{},built_in{},built_out{},verify_in{},verify_out{},bytes{};
    int issuer{},builder{},verifier{},verdict{-1};
    std::string proof;
};
struct Event {
    std::string line;
    I stamp{},flush_return{};
    std::uint64_t tiles{},attempts{},accepted{},cancelled{};
    int issuer{},entries{};
};
struct Trial {
    std::string which;
    int index=0,mode=0;
    bool panel_pause=false;
    bool build=false,natural=false,invalid=false,replace=false,after=false,fatal=false,early=false;
    int tap[2]{-1,-1};
    EngineStats stats;
    ScriptPool pool;
    AttemptProfile timing;
    std::atomic<bool> stop{false};
    std::atomic<int> calls{0},output{0},releases{0},seen{0};
    std::atomic<I> read_hold{0},read_eof{0},dropped{0},drop_enter{0},read_renewal{0};
    std::array<Record,4> rec{};
    std::array<Event,12> events{};
    std::array<int,7> first{};
    std::mutex mu;
    std::condition_variable cv;
    bool entered=false,pass=false,team_start=false;
    I trigger{},returned{},opened{},written{},begin{},again{},replaced{},stopped{},joined{},resume{};
    int frozen=-1,queued=-1,drop_owner=0,read_owner=0,expected=0;
    std::ostringstream commands; // controller thread only
    void signal() {
        std::unique_lock<std::mutex> lock(mu);
        check(!entered,"duplicate proof checkpoint");
        trigger=ns();
        entered=true;
        cv.notify_one();
        if (!natural) check(cv.wait_for(lock,seconds(5),[&]{return pass;}),"controlled proof timeout");
        returned=ns();
    }
    void release(){
        std::lock_guard<std::mutex> lock(mu);
        opened=ns();
        pass=true;
        cv.notify_one();
    }
    std::string frame(int seq,int rate,bool trim) {
        const auto ms=duration_cast<milliseconds>(system_clock::now().time_since_epoch()).count();
        return "NIF1 "+std::to_string(ms)+" "+std::to_string(seq)+" "+std::to_string(rate)+(trim?" 1\n":" 0\n");
    }
    void send(const std::string& line) {
        const auto start=ns();
        check(::write(tap[1],line.data(),line.size())==ssize_t(line.size()),"command write");
        const auto end=ns();
        std::istringstream input(line);
        std::string tag;
        I wall,seq,rate,trim;
        while(input>>tag>>wall>>seq>>rate>>trim)
            commands<<"command "<<seq<<' '<<start<<' '<<end<<' '<<rate<<'\n';
    }
    void hangup(){
        const auto start=ns();
        check(::close(tap[1])==0,"hangup");
        commands<<"closed "<<start<<'\n';
        tap[1]=-1;
    }
    int pending() const {
        int n=-1;
        check(::ioctl(tap[1],FIONREAD,&n)==0,"FIONREAD on controller");
        return n;
    }
    void configure(std::string test,int k,int mode_){
        which=std::move(test); index=k; mode=mode_;
        panel_pause=which=="panel_hold" || which=="drop_panel" || which=="panel_eof" || which=="panel_fail_swap";
        early=which=="early_build" || which=="drop_early" || which=="early_eof";
        natural=which=="natural_build" || which=="natural_verify" || early;
        build=which=="early_build" || which=="natural_build" || which=="build_stall" || which=="stale_build" ||
              which=="build_exception" || which=="drop_build" || which=="trim_build";
        invalid=which=="reject" || which=="reject_swap" || which=="reject_eof" ||
                which=="reject_drop" || which=="reject_trim";
        replace=which=="panel_fail_swap" || which=="stale_build" || which=="stale_verified" || which=="reject_swap" || which=="build_exception";
        after=replace;
        const bool valid_drop=which=="drop_exception" || which=="drop_build" ||
                              which=="drop_pending" || which=="drop_trim" || which=="drop_early" || which=="drop_panel";
        fatal=invalid || which=="panel_fail_swap" || which=="build_exception" || valid_drop;
        expected=index+int((!fatal || valid_drop) && !replace);
        check(k>=0 && k<=1 && ::pipe(tap)==0,"fixture init");
    }
    ~Trial(){if(tap[0]>=0)::close(tap[0]);if(tap[1]>=0)::close(tap[1]);}
};
Trial* test=nullptr;
// Only the issuer flushes this capture. The ACK stamp precedes formatting,
// sync() observes entry into the sink, and flush() returns after it has copied
// the line. None is a timestamp for a downstream reader.
thread_local Event* flushing=nullptr;
extern "C" std::ostream& __real__ZNSo5flushEv(std::ostream*);
extern "C" std::ostream& __wrap__ZNSo5flushEv(std::ostream* stream) {
    flushing=nullptr;
    auto& out=__real__ZNSo5flushEv(stream);
    if(flushing) {
        flushing->flush_return=ns();
        flushing=nullptr;
    }
    return out;
}
struct Capture final:std::stringbuf {
    int sync() override {
        auto& t=*test;
        int n=t.output.load();
        check(n<int(t.events.size()),"event capacity");
        auto& e=t.events[n];
        e.stamp=ns(); e.issuer=tid();
        e.tiles=t.stats.tiles; e.attempts=t.stats.attempts; e.accepted=t.stats.accepted;
        e.cancelled=t.stats.cancelled; e.entries=t.calls;
        e.line=str();
        check(!e.line.empty() && e.line.back()=='\n',"flush format");
        str("");
        if(t.early && t.index)flushing=&e;
        ++t.output;
        return 0;
    }
};
void drop() {
    auto& t=*test;
    if (!t.calls) return; // startup trim
    t.drop_enter=ns();
    t.drop_owner=tid();
    ++t.releases;
    if(t.which=="drop_exception" || t.which=="reject_drop" || t.which=="drop_build" ||
       t.which=="drop_early" || t.which=="drop_panel" || t.which=="drop_pending" || t.which=="drop_trim" || t.which=="reject_trim")
        throw std::runtime_error("controlled reclaim failure");
    t.dropped=ns(); // no CUDA: only the end of a synthetic reclaim
}
void observe_read(int fd,const void* bytes,ssize_t n) {
    if(!test || fd!=test->tap[0] || !test->calls || n<0) return;
    auto& t=*test;
    I at=ns();
    t.read_owner=tid();
    if(!n){t.read_eof=at;return;}
    std::string_view s(static_cast<const char*>(bytes),std::size_t(n));
    if(s.find(" 3 0 ")!=s.npos){t.read_hold=at; ++t.seen;}
    if(s.find(" 4 0 ")!=s.npos)t.read_renewal=at;
}
}
extern "C" ssize_t __real_read(int,void*,size_t);
extern "C" ssize_t __real___read_chk(int,void*,size_t,size_t);
extern "C" ssize_t __wrap_read(int fd,void* data,size_t n) {
    auto r=__real_read(fd,data,n); int err=errno;
    observe_read(fd,data,r);errno=err;return r;
}
extern "C" ssize_t __wrap___read_chk(int fd,void* data,size_t n,size_t cap) {
    auto r=__real___read_chk(fd,data,n,cap); int err=errno;
    observe_read(fd,data,r);errno=err;return r;
}
extern "C" void __real__ZN5neuro4host12ComputeLeaseD1Ev(void*);
extern "C" void __wrap__ZN5neuro4host12ComputeLeaseD1Ev(void* p) {
    __real__ZN5neuro4host12ComputeLeaseD1Ev(p);
    if(test && test->calls) {
        auto& r=test->rec.at(test->calls-1);
        if(!r.lease && r.issuer==tid()) {
            r.lease=ns();
            if(test->early && test->calls-1==test->index) {
                if(test->index) {
                    auto& t=*test;
                    const auto& proof=t.rec.at(0);
                    // Read the state at lease exit, before signalling the
                    // controller. A concurrent TTL expiry may change duty later.
                    check(t.stats.inference_duty==1000 && t.stats.jobs==1,"unexpected second lease");
                    t.first={int(t.stats.attempts),int(t.stats.accepted),int(t.stats.submits),int(t.stats.tiles),
                             t.output.load(),t.releases.load(),int(proof.verdict==0 && !proof.proof.empty())};
                }
                test->signal();
            }
        }
    }
}
// Only the controlled panel cases wait here. Timed runs go straight through.
// The controller sends HOLD/EOF while this call is outstanding, then allows
// the real panel to complete. Failure injection tests job replacement too.
extern "C" decltype(neuro::pearl::materialize_proof_panel) __real__ZN5neuro5pearl23materialize_proof_panelERNS0_13PreparedInputEii;
extern "C" neuro::fullk::Input __wrap__ZN5neuro5pearl23materialize_proof_panelERNS0_13PreparedInputEii(
        neuro::pearl::PreparedInput& input,int row,int col) {
    auto* t=test;
    if(t && t->panel_pause) {
        const auto& r=t->rec.at(t->index);
        check(r.lease && r.issuer!=tid(),"panel must run on worker after lease");
        t->signal();
    }
    auto panel=__real__ZN5neuro5pearl23materialize_proof_panelERNS0_13PreparedInputEii(input,row,col);
    if(t && t->which=="panel_fail_swap")throw std::runtime_error("controlled panel failure");
    return panel;
}
extern "C" decltype(cp_proof_build) __real_cp_proof_build;
extern "C" int __wrap_cp_proof_build(const uint8_t* h,size_t hl,const uint8_t* config,size_t cl,
    const int8_t* a,const int8_t* bt,int m,int n,int k,int rank,int tr,int tc,int layout,
    char* out,size_t cap,char* err,size_t errcap) {
    auto& t=*test;
    int i=t.calls-1;
    auto& r=t.rec.at(i);
    check(!r.builder && hl==76 && k==4096 && rank==128 && a && !bt,"unexpected build");
    r.builder=tid();
    const bool target=i==t.index && t.build;
    if(target && t.team_start){
        // Align arrivals before waking the HOLD writer and entering the real build.
        std::cout<<"ready\n"<<std::flush;
        char go{};
        check(::read(STDIN_FILENO,&go,1)==1 && go=='G',"team start");
    }
    if(target && !t.after && !t.early)t.signal();
    r.built_in=ns();
    int rc=__real_cp_proof_build(h,hl,config,cl,a,bt,m,n,k,rank,tr,tc,layout,out,cap,err,errcap);
    r.built_out=ns();
    check(!rc,"real build failed");
    r.proof=out;
    r.bytes=r.proof.size();
    if(target && t.after)t.signal();
    if(target && t.which=="build_exception")throw std::runtime_error("controlled builder failure");
    return rc;
}
extern "C" decltype(cp_proof_verify) __real_cp_proof_verify;
extern "C" int __wrap_cp_proof_verify(const uint8_t* h,size_t hl,const uint8_t* proof,size_t len,
    const uint8_t* target,uint32_t version,char* err,size_t errcap) {
    auto& t=*test;
    int i=t.calls-1;
    auto& r=t.rec.at(i);
    check(!r.verifier && hl==76 && len>256 && version==3 && r.proof.size()==len &&
          !std::memcmp(r.proof.data(),proof,len),"mutation before verify");
    r.verifier=tid();
    bool selected=i==t.index && !t.build;
    std::string damaged;
    if(selected && t.invalid) {
        damaged=r.proof;
        auto& b=damaged[len/2];
        b=b=='A'?'B':'A'; // change a private copy only, retain real verdict
        proof=reinterpret_cast<const uint8_t*>(damaged.data());
    }
    if(selected && !t.after && !t.early && !t.panel_pause)t.signal();
    r.verify_in=ns();
    int rc=__real_cp_proof_verify(h,hl,proof,len,target,version,err,errcap);
    r.verify_out=ns();
    r.verdict=rc;
    check((rc!=0)==(selected && t.invalid) && (!rc || (err && *err)),"real verifier verdict");
    if(selected && t.after)t.signal();
    return rc;
}
namespace {
neuro::fullk::Result hit(const neuro::fullk::Input& x){
    // CPU oracle for one selected tile. Full signal and noise derived by
    // the real adapter. The coordinator independently checks all 32 words.
    neuro::pearl::PreparedInput a;
    a.noisy.shape=x.shape;
    a.noisy.bt_resident_stamp=x.bt_resident_stamp;
    a.signal_stamp=x.signal_stamp;
    a.signal_attempt=x.signal_attempt;
    a.a_noise_seed=x.a_noise_seed;
    neuro::pearl::fuse_noisy_a(a);
    const auto len=16u*neuro::fullk::inner;
    neuro::fullk::Input panel{};
    panel.shape={16,16};
    panel.a.assign(a.noisy.a.begin(),a.noisy.a.begin()+len);
    panel.bt.assign(a.noisy.bt.begin(),a.noisy.bt.begin()+len);
    const auto reference=neuro::fullk::reference(panel);
    neuro::fullk::Result result;
    result.jackpot_evaluated=result.jackpot_hit=true;
    result.jackpot_row=result.jackpot_col=0;
    result.winner=neuro::fullk::WinnerTranscript{x.shape,0,0,{}};
    for(int w=0;w<neuro::fullk::milestones;++w) result.winner->words[w]=reference.transcript.at(w*2);
    return result;
}
void exercise(const fs::path& path,const std::string& gen,const std::string& scenario,int index,int mode,bool team_start){
    Trial t;
    t.team_start=team_start;
    t.configure(scenario,index,mode);
    test=&t;
    auto& pool=t.pool;
    auto& stats=t.stats;
    auto& profile=t.timing;
    const bool forked=mode==1;
    const bool warm=scenario=="warm";
    const bool eof=scenario=="eof" || scenario=="reject_eof" || scenario=="early_eof" || scenario=="panel_eof";
    const bool late_close=scenario=="held_eof";
    const bool ttl=scenario=="ttl";
    const bool split_trim=scenario=="trim_split" || scenario=="trim_build" ||
                          scenario=="drop_trim" || scenario=="reject_trim";
    const bool escalate=split_trim || scenario=="trim_joint";
    const bool batch=scenario=="queued" || escalate;
    const bool stop_early=scenario=="stop";
    const bool second=scenario=="resume";
    const bool timed=scenario!="unprofiled";
    std::atomic<bool> again_written{false};
    const bool controlled=!t.natural;
    const bool compact=t.natural || scenario=="slow_verify" || scenario=="unprofiled";
    const bool pending=scenario=="drop_pending";
    const bool drop_error=scenario=="drop_exception" || scenario=="reject_drop" ||
                          scenario=="drop_build" || scenario=="drop_early" || scenario=="drop_panel" || pending ||
                          scenario=="drop_trim" || scenario=="reject_trim";
    const auto job=notify("proof",easy_target());
    if(!pending)pool.acknowledge_submits(SubmitBurst::normal);
    else check(index==1 && forked,"need two claims");
    Coordinator coordinator;
    check(fs::is_regular_file(path) && !fs::exists(path.string()+".copy"),"fresh ledger required");
    MinerLedger ledger(path,scope);
    Capture capture;
    std::ostream output(&capture);
    InferenceGate gate({},stats.inference_duty,drop,&output,t.tap[0],&stats.tiles,gen);
    auto opt=options();
    opt.gate=&gate;
    opt.timing=timed?&profile:nullptr;
    opt.defer_a_noise=true;
    opt.reserve_group=true;
    opt.max_attempts=4; // larger than the maximum number of valid entries
    opt.result_queue_cap=1;
    if(compact) opt.shape={1536,5120};
#ifdef WITH_WORKER
    opt.proof_worker=forked;
#else
    check(mode==0,"stock with worker");
#endif
    const auto grid=neuro::fullk::tile_count(opt.shape);
    const Compute compute=[&](const neuro::fullk::Input& x) {
        const auto start=ns();
        int i=t.calls++;
        check(i<=index+int(second) && x.signal_attempt==unsigned(i),"extra entry or stale index");
        auto& r=t.rec.at(i);
        r.issuer=tid(); r.when=start;
        if(second && i==1)until([&]{return again_written.load();},"hold on second entry");
        auto out=hit(x);
        r.done=ns();
        return out;
    };
    t.send(t.frame(1,0,true));
    std::thread engine([&]{run_miner(coordinator,ledger,pool,compute,opt,t.stop,stats);});
    until([&]{return t.output==1 && stats.inference_duty==0;},"initial trim");
    pool.push(job);
    until([&]{return stats.jobs==1;},"ScriptPool initial job");
    t.send(t.frame(2,1000,false));
    {
        std::unique_lock<std::mutex> lock(t.mu);
        check(t.cv.wait_for(lock,seconds(5),[&]{return t.entered;}),"proof did not reach target");
    }
    if(pending)until([&]{return stats.submits==1 && !stats.accepted;},"missing outstanding request");
    else if(controlled && index)until([&]{return stats.accepted==unsigned(index);},"previous accept missing");
    if(t.early && index) {
        const std::array<int,7> complete{1,1,1,int(grid),2,0,1};
        check(t.first==complete,
              "first hit incomplete before second HOLD");
    }
    auto command=t.frame(3,0,!warm && !escalate);
    if(batch && !split_trim) command+=t.frame(4,0,escalate);
    t.begin=ns();
    if(eof)t.hangup(); else t.send(command);
    if(split_trim){
        until([&]{return t.read_hold!=0;},"warm HOLD unread");
        check(!t.releases && t.output==1,"unexpected action on warm HOLD");
        t.send(t.frame(4,0,true));
    }
    t.written=ns();
    if(controlled) {
        if(forked){
            until([&]{return eof?t.read_eof!=0:t.read_hold!=0;},"HOLD/EOF not consumed during proof");
            if(!warm)until([&]{return drop_error?t.releases>0:t.dropped!=0;},"reclaim not reached during proof");
            if(escalate)check(t.read_renewal && t.read_hold<=t.read_renewal &&
                              t.read_renewal<=t.drop_enter,"reclaim without ordered reads");
        }
        if(late_close)t.hangup();
        if(t.replace){
            pool.push(notify("replacement",miss_target()));
            until([&]{return stats.jobs==2;},"replacement not processed");
            t.replaced=ns();
        }
        if(stop_early){t.stopped=ns();t.stop=true;}
        if(ttl){
            std::this_thread::sleep_for(milliseconds(385));
            t.send(t.frame(4,0,false));
            t.again=ns();
            until([&]{return t.read_renewal!=0;},"fresh HOLD ignored after expiry");
        }else std::this_thread::sleep_for(milliseconds(15));
        t.queued=t.tap[1]>=0?t.pending():-1;
        t.frozen=int(t.calls==index+1 && stats.inference_duty==1000 && t.output==1+index &&
                 stats.attempts==unsigned(index) && stats.tiles==index*grid && stats.found==unsigned(index)
                 && stats.accepted==unsigned(pending?0:index) && stats.submits==unsigned(index) && !stats.fatal
                 && pool.count_method("mining.submit")==index && stats.cancelled==0);
        check(t.frozen==1,"credit or ACK before release");
        if(t.tap[1]>=0)check(t.queued==(forked?0:int(command.size())),"unexpected unread bytes");
        t.release();
        if(pending){
            // Both replies remain outstanding until after the failed reclaim.
            until([&]{return stats.submits==2;},"verified hit lost during shutdown");
            pool.push(R"({"id":3,"result":true})");
            pool.push(R"({"id":2,"result":true})");
        }
    }
    const auto ordinary=[&](int expected){
        return stats.accepted==unsigned(expected) && stats.cancelled==unsigned(t.replace && !t.fatal);
    };
    if(t.fatal) until([&]{return stats.fatal.load();},"fatal error missing");
    else if(eof || late_close) until([&]{return stats.inference_duty==-1 && ordinary(t.expected);},"terminal loss");
    else {
        const int events=batch?4:3;
        until([&]{return t.output==events && stats.inference_duty==0 && ordinary(t.expected);},"missing hold or acceptance");
        if(second){
            check(index==0 && t.calls==1 && t.output==3 && t.releases==1,"resume precondition");
            t.resume=ns();
            t.send(t.frame(4,1000,false));
            until([&]{return t.calls==2;},"no second entry after positive grant");
            t.send(t.frame(5,0,false));
            t.again=ns();
            again_written=true;
            ++t.expected;
            until([&]{return t.output==5 && stats.inference_duty==0 && ordinary(2);},"missing second ACK");
        } else if(!stop_early && !batch && !ttl){
            t.send(t.frame(4,0,false));
            t.again=ns();
            until([&]{return t.output==4 && stats.inference_duty==0;},"renewal");
        }
    }
    if(!t.stopped)t.stopped=ns();
    t.stop=true;
    pool.wake_receive();
    engine.join();
    t.joined=ns();
    test=nullptr;
    auto& target=t.rec.at(index);
    check(t.calls==index+1+int(second) && !stats.misses && !stats.stale && !stats.rejected &&
          !stats.duplicates && !stats.unmatched_responses && !stats.unknown && stats.connections==1
          && stats.jobs==1u+unsigned(t.replace) && ledger.healthy(),"unexpected work");
    check(stats.attempts==unsigned(t.expected) && stats.found==unsigned(t.expected) &&
          stats.tiles==grid*t.expected && stats.accepted==unsigned(t.expected) &&
          stats.submits==unsigned(t.expected) && stats.cancelled==unsigned(t.replace && !t.fatal) &&
          stats.fatal==t.fatal && stats.errors==unsigned(t.fatal) &&
          pool.count_method("mining.submit")==t.expected && pool.count_method("mining.authorize")==1 &&
          profile.hits.size()==(timed?unsigned(t.expected):0) && !profile.overflow,"settlement mismatch");
    if(t.invalid)check(stats.last_error.find("real proof verification failed:")!=std::string::npos,"masked rejection");
    if(scenario=="panel_fail_swap"){
        check(stats.last_error.find("controlled panel failure")!=std::string::npos,"masked panel failure");
        check(t.output==1 && t.replaced && !target.builder && !target.verifier,"unexpected proof or ACK");
    }
    if(scenario=="build_exception")check(stats.last_error.find("controlled builder failure")!=std::string::npos,"masked builder failure");
    if(drop_error && !t.invalid){
        check(stats.last_error.find("controlled reclaim failure")!=std::string::npos,"masked control failure");
        check(stats.inference_duty==-1 && t.output==1+index,"premature drain after failed reclaim");
    }
    if(!eof) check(t.read_hold && t.seen==1,"hold read count");
    if(eof)check(t.read_eof && !t.read_hold,"missing EOF read");
    check(t.read_owner==target.issuer && (warm?t.releases==0:(t.releases==1 && t.drop_owner==target.issuer)),
          "control ownership");
    if(controlled)check(t.returned>=t.opened && t.trigger<=t.begin && t.written<=t.opened,"barrier timing");
    const auto copy=path.string()+".copy";
    fs::copy_file(path,copy);
    MinerLedger reopened(copy,scope);
    auto parsed=parse_message(job).job;
    parsed.shape=opt.shape;
    auto plan=reopened.claim(parsed);
    check(plan.series==1 && plan.index==unsigned(t.calls) && reopened.healthy() &&
          report_field(ledger.report_json(),"proof","uncertain")==0 &&
          report_field(reopened.report_json(),"proof","uncertain")==0 &&
          report_field(ledger.report_json(),"proof","next")==t.calls,"lost progress on reopen");
    std::cout<<t.commands.str()<<"group "<<scenario<<' '<<index<<' '<<mode<<' '<<gen<<' '<<grid<<' '<<timed<<'\n'
             <<"times "<<t.trigger<<' '<<t.returned<<' '<<t.begin<<' '<<t.written<<' '<<t.read_hold<<' '<<t.read_eof
             <<' '<<t.drop_enter<<' '<<t.dropped<<' '<<t.replaced<<' '<<t.opened<<' '<<t.stopped<<' '<<t.joined
             <<' '<<t.again<<' '<<t.read_renewal<<' '<<t.resume<<'\n'
             <<"control "<<t.read_owner<<' '<<t.drop_owner<<' '<<t.releases<<' '<<t.seen<<' '<<t.frozen<<' '<<t.queued<<'\n';
    if(t.early && index) {
        const auto& ack=t.events.at(2);
        check(ack.line.rfind("NDRAIN2 3 ",0)==0 && ack.flush_return>=ack.stamp,
              "missing third command flush return");
        std::cout<<"flush_return 3 "<<ack.flush_return<<'\n';
        std::cout<<"first";
        for(const int value:t.first)std::cout<<' '<<value;
        std::cout<<'\n';
    }
    if(escalate)std::cout<<"trim_read "<<t.read_renewal<<'\n';
    for(int i=0;i<t.calls;++i){
        auto& r=t.rec[i];
        if(scenario=="panel_fail_swap"){
            check(!i && r.when<=r.done && r.done<=r.lease && r.lease<=t.trigger,"failed panel ordering");
        }else{
            check(r.issuer==target.issuer && r.builder==target.builder && (r.issuer!=r.builder)==forked,"proof ownership");
            check(r.when<=r.done && r.done<=r.lease && r.lease<=r.built_in && r.built_in<=r.built_out,"lease timing");
            const bool verify_skipped=(scenario=="stale_build" || scenario=="build_exception") && i==index;
            if(verify_skipped)check(!r.verifier && !r.verify_in && !r.verify_out && r.verdict==-1,"unwanted verification");
            else check(r.builder==r.verifier && r.built_out<=r.verify_in && r.verify_in<r.verify_out &&
                       (r.verdict!=0)==(t.invalid && i==index),"verification timing");
        }
        std::cout<<"call "<<i<<' '<<r.issuer<<' '<<r.builder<<' '<<r.verifier<<' '<<r.when<<' '<<r.done<<' '<<r.lease
                 <<' '<<r.built_in<<' '<<r.built_out<<' '<<r.verify_in<<' '<<r.verify_out<<' '<<r.verdict<<' '<<r.bytes<<'\n';
        if(!r.builder)continue;
        // Local synthetic proof bytes allow exact paired identity checks.
        std::ofstream out(path.string()+"."+std::to_string(i)+".proof",std::ios::binary);
        out<<r.proof;out.close();check(bool(out),"proof archive");
    }
    for(int i=0;i<t.output;++i){
        auto& e=t.events[i];
        check(e.issuer==target.issuer,"event emitted by non-owner");
        std::cout<<"event "<<e.stamp<<' '<<e.issuer<<' '<<e.entries<<' '<<e.attempts<<' '<<e.tiles<<' '<<e.accepted
                 <<' '<<e.cancelled<<' '<<e.line;
    }
    if(timed)std::cout<<"pending "<<ns(profile.pending.done)<<' '<<ns(profile.pending.before_proof)<<' '
             <<ns(profile.pending.after_proof)<<' '<<ns(profile.pending.after_verify)<<'\n';
    for(const auto& z:profile.hits)std::cout<<"hit "<<ns(z.done)<<' '<<ns(z.before_proof)<<' '<<ns(z.after_proof)<<' '
             <<ns(z.after_verify)<<' '<<ns(z.ledger_begin)<<' '<<ns(z.ledger_end)<<' '<<ns(z.finish)<<'\n';
    std::cout<<"stats "<<t.calls<<' '<<stats.attempts<<' '<<stats.found<<' '<<stats.tiles<<' '<<stats.submits<<' '
             <<stats.accepted<<' '<<stats.cancelled<<' '<<stats.fatal<<' '<<stats.errors<<' '<<stats.jobs<<' '
             <<stats.inference_duty<<' '<<stats.unknown<<' '<<plan.index<<'\n'
             <<"ledger "<<ledger.report_json()<<"\nreopened "<<reopened.report_json()<<'\n';
    if(t.fatal)std::cout<<"failure "<<(t.invalid?"verification":drop_error?"reclaim":scenario=="panel_fail_swap"?"panel":"builder")<<'\n';
    check(bool(std::cout),"trace export");
}
}
int main(int argc,char** argv){
    alarm(12);
    if(argc==3 && std::string(argv[1])=="init"){
        check(!fs::exists(argv[2]),"template exists");
        MinerLedger seed(argv[2],scope);
        check(seed.healthy() && seed.connection()==0,"template");
        std::cout<<seed.report_json()<<'\n';
    }else{
        const bool align=argc==8 && std::string(argv[7])=="--team-start";
        const bool team=align || (argc==8 && std::string(argv[7])=="--rayon-two");
        check((argc==7 || team) && std::string(argv[1])=="run","arguments");
        if(team){
            const std::string scenario=argv[4], attempt=argv[5];
            check((scenario=="natural_build" && attempt=="0") ||
                  (scenario=="early_build" && (attempt=="0" || attempt=="1")),"team case");
            // The test launcher clears the inherited environment before exec.
            check(::setenv("RAYON_NUM_THREADS","2",1)==0,"Rayon configuration");
            const auto* threads=std::getenv("RAYON_NUM_THREADS");
            check(threads && std::strcmp(threads,"2")==0,"Rayon setting");
            std::cout<<"rayon "<<threads<<'\n'<<std::flush;
        }
        exercise(argv[2],argv[3],argv[4],std::stoi(argv[5]),std::stoi(argv[6]),align);
    }
    return 0;
}
