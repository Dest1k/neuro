// SPDX-License-Identifier: MIT
// Linux CPU only. Inject control from the real B-noise preparation path.
#include "fixture.hpp"
#include <cp_noise.h>
#include <array>
#include <chrono>
#include <cstring>
#include <sys/syscall.h>
#include <unistd.h>

namespace {
using namespace std::chrono;
using I=std::int64_t;
using Clock=steady_clock;
constexpr char scope[]="PREPHOLD1-closed";
I ns(Clock::time_point t=Clock::now()){return duration_cast<nanoseconds>(t.time_since_epoch()).count();}
int tid(){return static_cast<int>(syscall(SYS_gettid));}
void check(bool good,const char* why){
    if(!good){std::cerr<<"FAIL "<<why<<std::endl;std::_Exit(2);}
}
template<class F> void until(F ok,const char* why){
    const auto limit=Clock::now()+seconds(5);
    while(!ok() && Clock::now()<limit)std::this_thread::sleep_for(microseconds(100));
    check(ok(),why);
}
struct Trial {
    std::string scenario,generation;
    int tap[2]{-1,-1};
    std::atomic<bool> stop{false},job_started{false};
    std::atomic<int> calls{0},releases{0},finish_compute{0};
    std::atomic<I> prepare{0},read3{0},read5{0},read_eof{0};
    I compute_when=0,compute_done=0,drops[2]{};
    int prepare_owner=0,compute_owner=0,drop_owner=0;
    EngineStats stats;
    ScriptPool pool;
    std::ostringstream commands,events;
    I send(const std::string& line){
        const auto start=ns();
        check(::write(tap[1],line.data(),line.size())==ssize_t(line.size()),"command write");
        const auto end=ns();
        std::istringstream input(line);
        std::string tag;
        I wall,seq,rate,trim;
        while(input>>tag>>wall>>seq>>rate>>trim)
            commands<<"command "<<seq<<' '<<start<<' '<<end<<' '<<rate<<'\n';
        return start;
    }
    std::string frame(int seq,int rate,bool trim){
        const auto ms=duration_cast<milliseconds>(system_clock::now().time_since_epoch()).count();
        return "NIF1 "+std::to_string(ms)+" "+std::to_string(seq)+" "+std::to_string(rate)+(trim?" 1\n":" 0\n");
    }
    void hangup(){
        commands<<"closed "<<ns()<<'\n';
        check(::close(tap[1])==0,"hangup");
        tap[1]=-1;
    }
    ~Trial(){if(tap[0]>=0)::close(tap[0]);if(tap[1]>=0)::close(tap[1]);}
};
Trial* test=nullptr;
void drop(){
    auto& t=*test;
    if(!t.job_started)return;
    const int index=t.releases++;
    check(index<2,"duplicate reclaim");
    t.drop_owner=tid();
    t.drops[index]=ns();
    if(t.scenario=="drop_error" && !index)throw std::runtime_error("controlled prepare reclaim failure");
}
void observe_read(int fd,const void* bytes,ssize_t n){
    if(!test || fd!=test->tap[0] || !test->job_started || n<0)return;
    auto& t=*test;
    const auto at=ns();
    if(!n){t.read_eof=at;return;}
    const std::string_view s(static_cast<const char*>(bytes),std::size_t(n));
    if(s.find(" 3 0 ")!=s.npos)t.read3=at;
    if(s.find(" 5 0 ")!=s.npos)t.read5=at;
}
}
extern "C" ssize_t __real_read(int,void*,size_t);
extern "C" ssize_t __real___read_chk(int,void*,size_t,size_t);
extern "C" ssize_t __wrap_read(int fd,void* data,size_t n){
    const auto result=__real_read(fd,data,n);const int error=errno;
    observe_read(fd,data,result);errno=error;return result;
}
extern "C" ssize_t __wrap___read_chk(int fd,void* data,size_t n,size_t cap){
    const auto result=__real___read_chk(fd,data,n,cap);const int error=errno;
    observe_read(fd,data,result);errno=error;return result;
}
extern "C" decltype(pearl_job_key) __real_pearl_job_key;
extern "C" void __wrap_pearl_job_key(const uint8_t* header,int length,uint8_t* out){
    if(test && test->job_started && !test->prepare){
        test->prepare_owner=tid();
        test->prepare=ns();
    }
    __real_pearl_job_key(header,length,out);
}
namespace {
void exercise(const fs::path& path,const std::string& generation,const std::string& scenario){
    Trial t;
    I grant4=0;
    t.scenario=scenario;t.generation=generation;test=&t;
    check(::pipe(t.tap)==0,"fixture pipe");
    auto& pool=t.pool;
    auto& stats=t.stats;
    const auto job=notify("proof",easy_target());
    pool.acknowledge_submits(SubmitBurst::normal);
    Coordinator coordinator;
    check(fs::is_regular_file(path) && !fs::exists(path.string()+".copy"),"fresh ledger required");
    MinerLedger ledger(path,scope);
    InferenceGate gate({},stats.inference_duty,drop,&t.events,t.tap[0],&stats.tiles,generation);
    auto opt=options();
    opt.gate=&gate;
    opt.defer_a_noise=true;
    opt.reserve_group=true;
    opt.max_attempts=1;
    opt.result_queue_cap=1;
    opt.shape={1536,5120};
    opt.proof_worker=true;
    const Compute compute=[&](const neuro::fullk::Input&){
        const int index=t.calls++;
        check(index==0,"unexpected second compute");
        t.compute_owner=tid();
        t.compute_when=ns();
        neuro::fullk::Result result;
        result.jackpot_evaluated=true;
        result.jackpot_hit=false;
        until([&]{return t.finish_compute!=0;},"release controlled compute");
        t.compute_done=ns();
        return result;
    };
    t.send(t.frame(1,0,true));
    std::thread engine([&]{run_miner(coordinator,ledger,pool,compute,opt,t.stop,stats);});
    until([&]{return stats.inference_duty==0;},"initial trim");
    t.job_started=true;
    pool.push(job);
    until([&]{return stats.jobs==1;},"initial job");
    t.send(t.frame(2,1000,false));
    until([&]{return t.prepare!=0;},"real prepare entry");
    if(scenario=="eof"){
        t.hangup();
        until([&]{return stats.cancelled==1 && stats.attempts==0 && stats.inference_duty==-1;},"EOF cancellation");
    }else if(scenario=="warm"){
        until([&]{return t.calls==1;},"warm compute");
        t.finish_compute=1;
        until([&]{return stats.misses==1 && stats.attempts==1;},"warm settlement");
    }else{
        t.send(t.frame(3,0,true));
        if(scenario=="drop_error"){
            until([&]{return stats.fatal && stats.errors==1;},"prepare reclaim failure");
        }else{
            until([&]{return stats.cancelled==1 && stats.attempts==0;},"first cancellation");
            check(t.calls==0 && !t.compute_when,"compute entered before revocation");
            grant4=t.send(t.frame(4,1000,false));
            until([&]{return t.calls==1;},"next permitted compute");
            t.finish_compute=1;
            until([&]{return stats.misses==1 && stats.attempts==1;},"second settlement");
        }
    }
    t.stop=true;
    pool.wake_receive();
    engine.join();
    test=nullptr;
    const auto copy=path.string()+".copy";
    fs::copy_file(path,copy);
    MinerLedger reopened(copy,scope);
    auto parsed=parse_message(job).job;
    parsed.shape=opt.shape;
    auto plan=reopened.claim(parsed);
    const int attempts=scenario=="cancel"?1:scenario=="drop_error" || scenario=="eof"?0:1;
    const int cancelled=scenario=="cancel" || scenario=="eof";
    const int misses=scenario!="eof" && scenario!="drop_error";
    const int next=scenario=="cancel"?2:1;
    check(t.calls==int(scenario=="cancel" || scenario=="warm") && stats.attempts==unsigned(attempts) &&
          stats.cancelled==unsigned(cancelled) && stats.misses==unsigned(misses) &&
          stats.found==0 && stats.submits==0 && stats.accepted==0 && stats.fatal==(scenario=="drop_error") &&
          stats.errors==(scenario=="drop_error") && !stats.unknown && !stats.rejected && !stats.stale &&
          stats.tiles==uint64_t(misses)*neuro::fullk::tile_count(opt.shape) && stats.jobs==1 &&
          stats.connections==1 && ledger.healthy() && plan.series==1 && plan.index==unsigned(next) &&
          report_field(ledger.report_json(),"proof","uncertain")==0 &&
          report_field(reopened.report_json(),"proof","uncertain")==0,"settlement or ledger");
    check(t.releases==int(scenario!="warm") &&
          (scenario=="warm" || t.drop_owner==t.prepare_owner),"reclaim ownership");
    if(scenario=="cancel"){
        check(t.read3 && t.drops[0] && t.compute_when,"missing timestamps");
        check(t.compute_when>grant4,"next compute preceded grant");
    }else if(scenario=="warm"){
        check(t.compute_when && t.compute_done>=t.compute_when,"warm timestamps");
    }else if(scenario=="eof"){
        check(t.read_eof && t.drops[0] && !t.compute_when,"EOF timestamps");
    }else{
        check(t.read3 && t.drops[0] && !t.compute_when && stats.inference_duty==-1 &&
              stats.last_error.find("controlled prepare reclaim failure")!=std::string::npos,"masked reclaim failure");
    }
    std::cout<<t.commands.str()
             <<"group "<<scenario<<' '<<generation<<'\n'
             <<"metrics "<<t.prepare<<' '<<t.compute_when<<' '<<t.compute_done<<' '<<t.read3<<' '<<t.read5
             <<' '<<t.drops[0]<<' '<<t.drops[1]<<' '<<t.read_eof<<'\n'
             <<"control "<<t.prepare_owner<<' '<<t.compute_owner<<' '<<t.drop_owner<<' '<<t.releases<<' '<<t.calls<<'\n'
             <<"stats "<<stats.attempts<<' '<<stats.found<<' '<<stats.tiles<<' '<<stats.submits<<' '
             <<stats.accepted<<' '<<stats.cancelled<<' '<<stats.misses<<' '<<stats.fatal<<' '<<stats.errors<<' '
             <<stats.inference_duty<<' '<<stats.unknown<<' '<<plan.index<<'\n'
             <<"ledger "<<ledger.report_json()<<"\nreopened "<<reopened.report_json()<<'\n'
             <<t.events.str();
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
        check(argc==5 && std::string(argv[1])=="run","arguments");
        const std::string scenario=argv[4];
        check(scenario=="cancel" || scenario=="warm" || scenario=="eof" || scenario=="drop_error","scenario");
        check(::setenv("RAYON_NUM_THREADS","2",1)==0,"Rayon configuration");
        std::cout<<"rayon 2\n";
        exercise(argv[2],argv[3],scenario);
    }
    return 0;
}
