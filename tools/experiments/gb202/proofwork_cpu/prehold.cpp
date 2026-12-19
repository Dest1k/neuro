// SPDX-License-Identifier: MIT
// Linux CPU only. Inject control from the real B-noise preparation path.
#include "fixture.hpp"
#include <cp_noise.h>
#include <blake3.h>
#include <array>
#include <chrono>
#include <cstring>
#include <poll.h>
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
    std::atomic<I> prepare{0},read3{0},read4{0},read5{0},read_eof{0},perm_started{0},allocated{0};
    int ack[2]{-1,-1};
    I received=0,received5=0;
    bool watch_commit = false;
    std::atomic<I> first_chunk{0};
    I last_chunk = 0;
    int chunks = 0;
    bool same_read=false;
    std::string received_line,received_line5;
    I compute_when=0,compute_done=0,drops[2]{},admit=0;
    int prepare_owner=0,compute_owner=0,drop_owner=0,admit_result=-1,attempt=-1;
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
    void receive_ack(int seq,I& timestamp,std::string& record){
        pollfd input{ack[0],POLLIN,0};
        check(::poll(&input,1,5000)==1 && (input.revents & POLLIN),"missing ACK");
        char buf[512];
        const auto size=::read(ack[0],buf,sizeof buf);
        timestamp=ns();
        check(size>0 && buf[size-1]=='\n',"incomplete ACK");
        record.assign(buf,static_cast<std::size_t>(size));
        check(record.find('\n')==record.size()-1 &&
              record.rfind("NDRAIN2 "+std::to_string(seq)+" ",0)==0,"wrong ACK");
    }
    ~Trial(){
        for(int fd:tap)if(fd>=0)::close(fd);
        for(int fd:ack)if(fd>=0)::close(fd);
    }
};
struct Capture final:std::stringbuf {
    explicit Capture(Trial* value):owner(value){}
    Trial* owner;
    int expected=3;
    int sync() override {
        const auto line=str();
        owner->events<<line;
        // Transfer each drain to the controller, including the second HOLD.
        if(owner->ack[1]>=0 && line.rfind("NDRAIN2 "+std::to_string(expected)+" ",0)==0){
            check(line.size()<=512 && line.back()=='\n',"invalid ACK frame");
            check(::write(owner->ack[1],line.data(),line.size())==ssize_t(line.size()),"ACK write");
            expected+=2;
        }
        str("");
        return 0;
    }
};
Trial* test=nullptr;
thread_local Trial* preparing=nullptr;
thread_local Trial* committing=nullptr;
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
    const bool grant=s.find(" 4 1000 ")!=s.npos;
    if(grant)t.read4=at;
    if(s.find(" 5 0 ")!=s.npos){
        t.same_read=grant; // Actual read boundary, independent of timestamp resolution.
        t.read5=at;
    }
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
// Only this fixture observes the first 20 MiB Bt storage allocation on
// the preparation thread. Let the original allocator handle all errors.
extern "C" void* __real__Znwm(std::size_t);
extern "C" void* __wrap__Znwm(std::size_t bytes){
    void* memory=__real__Znwm(bytes);
    if(bytes==5120u*4096 && preparing && !preparing->allocated)
        preparing->allocated=ns();
    return memory;
}
// Only track full 64 KiB updates on the issuer after the job key.
// Keep hash inputs, scheduling and all ACK decisions in the real engine.
extern "C" decltype(blake3_hasher_update) __real_blake3_hasher_update;
extern "C" void __wrap_blake3_hasher_update(blake3_hasher* h,const void* bytes,size_t size){
    __real_blake3_hasher_update(h,bytes,size);
    if(committing && size==64*1024){
        if(++committing->chunks==1)committing->first_chunk=ns();
        if(committing->chunks==320)committing->last_chunk=ns();
    }
}
extern "C" decltype(pearl_job_key) __real_pearl_job_key;
extern "C" void __wrap_pearl_job_key(const uint8_t* header,int length,uint8_t* out){
    if(test && test->job_started && !test->prepare){
        if(test->scenario=="resume_alloc")preparing=test;
        if(test->watch_commit)committing=test;
        test->prepare_owner=tid();
        test->prepare=ns();
    }
    __real_pearl_job_key(header,length,out);
}
extern "C" bool __real__ZN5neuro4host13InferenceGate14admit_preparedEPl(void*,std::int64_t*);
extern "C" bool __wrap__ZN5neuro4host13InferenceGate14admit_preparedEPl(void* gate,std::int64_t* read_ns){
    const bool result=__real__ZN5neuro4host13InferenceGate14admit_preparedEPl(gate,read_ns);
    if(test && test->job_started){test->admit=ns();test->admit_result=result;}
    return result;
}
extern "C" decltype(pearl_build_perm_pairs_b) __real_pearl_build_perm_pairs_b;
extern "C" void __wrap_pearl_build_perm_pairs_b(const uint8_t* seed,int k,int rank,uint32_t* out){
    if(test && (preparing || test->scenario=="resume_split" || test->scenario=="warm") &&
       !test->perm_started){
        test->perm_started=ns();
        preparing=nullptr;
    }
    __real_pearl_build_perm_pairs_b(seed,k,rank,out);
}
namespace {
void exercise(const fs::path& path,const std::string& generation,const std::string& scenario,bool watch_commit){
    Trial t;
    t.watch_commit=watch_commit;
    I grant4=0;
    t.scenario=scenario;t.generation=generation;test=&t;
    check(::pipe(t.tap)==0,"fixture pipe");
    const bool second_hold=scenario=="resume_hold" || scenario=="resume_split" || scenario=="resume_alloc";
    const bool immediate=scenario=="resume" || second_hold;
    const bool hold_only=scenario=="commit_hold";
    if(immediate || hold_only)check(::pipe(t.ack)==0,"ACK pipe");
    auto& pool=t.pool;
    auto& stats=t.stats;
    const auto job=notify("proof",easy_target());
    pool.acknowledge_submits(SubmitBurst::normal);
    Coordinator coordinator;
    check(fs::is_regular_file(path) && !fs::exists(path.string()+".copy"),"fresh ledger required");
    MinerLedger ledger(path,scope);
    Capture capture{&t};
    std::ostream output(&capture);
    InferenceGate gate({},stats.inference_duty,drop,&output,t.tap[0],&stats.tiles,generation);
    auto opt=options();
    opt.gate=&gate;
    opt.defer_a_noise=true;
    opt.reserve_group=true;
    opt.max_attempts=1;
    opt.result_queue_cap=1;
    opt.shape={1536,5120};
#ifdef NEURO_PREHOLD_DIRECT
    opt.proof_worker=false;
#else
    opt.proof_worker=true;
#endif
    const Compute compute=[&](const neuro::fullk::Input& input){
        const int index=t.calls++;
        check(index==0,"unexpected second compute");
        t.attempt=static_cast<int>(input.signal_attempt);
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
    if(watch_commit)until([&]{return t.first_chunk!=0;},"first Bt chunk");
    if(scenario=="eof"){
        t.hangup();
        until([&]{return stats.cancelled==1 && stats.attempts==0 && stats.inference_duty==-1;},"EOF cancellation");
    }else if(scenario=="warm"){
        until([&]{return t.calls==1;},"warm compute");
        t.finish_compute=1;
        until([&]{return stats.misses==1 && stats.attempts==1;},"warm settlement");
    }else if(hold_only){
        t.send(t.frame(3,0,true));
        t.receive_ack(3,t.received,t.received_line);
        until([&]{return stats.cancelled==1 && stats.inference_duty==0;},"HOLD through admission");
    }else if(immediate){
        t.send(t.frame(3,0,true));
        t.receive_ack(3,t.received,t.received_line);
        grant4=t.send(t.frame(4,1000,false));
        if(scenario=="resume"){
            until([&]{return t.calls==1;},"resume compute");
            t.finish_compute=1;
            until([&]{return stats.misses==1 && stats.attempts==1;},"resume settlement");
        }else{
            if(scenario=="resume_split")
                until([&]{return t.perm_started!=0;},"permutation entry");
            if(scenario=="resume_alloc")
                until([&]{return t.allocated!=0;},"Bt allocation");
            t.send(t.frame(5,0,true));
            t.finish_compute=1;
            t.receive_ack(5,t.received5,t.received_line5);
            // Reading an ACK does not imply the attempt has settled.
            until([&]{return t.calls!=0 || (t.read5!=0 && stats.inference_duty==0 &&
                          stats.cancelled==1);},"second revocation");
        }
    }else{
        t.send(t.frame(3,0,true));
        if(scenario=="drop_error"){
            until([&]{return stats.fatal && stats.errors==1;},"prepare reclaim failure");
        }else{
            until([&]{return stats.cancelled==1 && stats.attempts==0;},"first cancellation");
            check(t.calls==0,"compute entered before revocation");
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
    const int attempts=(scenario=="warm" || scenario=="cancel" || scenario=="resume");
    const int cancelled=(scenario=="cancel" || scenario=="eof" || second_hold || hold_only);
    const int misses=attempts;
    const int next=scenario=="cancel"?2:1;
    const int expected_calls=attempts;
    check(t.calls==expected_calls && stats.attempts==unsigned(attempts) &&
          stats.cancelled==unsigned(cancelled) && stats.misses==unsigned(misses) &&
          stats.found==0 && stats.submits==0 && stats.accepted==0 && stats.fatal==(scenario=="drop_error") &&
          stats.errors==(scenario=="drop_error") && !stats.unknown && !stats.rejected && !stats.stale &&
          stats.tiles==uint64_t(misses)*neuro::fullk::tile_count(opt.shape) && stats.jobs==1 &&
          stats.connections==1 && ledger.healthy() && plan.series==1 && plan.index==unsigned(next) &&
          report_field(ledger.report_json(),"proof","uncertain")==0 &&
          report_field(reopened.report_json(),"proof","uncertain")==0,"settlement or ledger");
    check((second_hold && !t.same_read ? (t.releases>=1 && t.releases<=2) :
           t.releases==int(scenario!="warm")) &&
          (scenario=="warm" || t.drop_owner==t.prepare_owner),"reclaim ownership");
    if(hold_only){
        check(t.read3 && t.drops[0]>=t.read3 && t.received>=t.drops[0] &&
              t.admit_result==0 && t.admit>=t.last_chunk && !t.compute_when &&
              t.events.str().find(t.received_line)!=std::string::npos,"HOLD ordering");
    }else if(immediate){
        check(t.read3 && t.drops[0] && t.received && grant4>=t.received &&
              t.events.str().find(t.received_line)!=std::string::npos,"grant before received ACK");
        if(scenario=="resume"){
            check(t.calls==1 && t.admit_result==1 && t.read4>=grant4 && t.compute_when>=t.admit &&
                  t.attempt==0 && next==1,"original attempt not resumed");
        }else{
            check(t.received5>=t.read5 && t.events.str().find(t.received_line5)!=std::string::npos,
                  "missing second ACK receipt");
            check(t.calls==0 && !t.compute_when && t.admit_result==0 && t.read5 &&
                  (scenario!="resume_split" || t.perm_started),"expected second HOLD before Compute");
        }
    }else if(scenario=="cancel"){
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
    if(scenario=="resume_alloc"){
        check(t.allocated && t.allocated<t.perm_started,"missing Bt allocation interval");
        std::cout<<"allocated "<<t.allocated<<'\n';
    }
    if(watch_commit){
        check(t.chunks==320 && t.last_chunk>t.first_chunk,"incomplete Bt commitment");
        std::cout<<"commit "<<t.first_chunk<<' '<<t.last_chunk<<' '<<t.chunks<<'\n';
    }
    if(second_hold)std::cout<<"receipt5 "<<t.received5<<' '<<t.same_read<<'\n';
    std::cout<<t.commands.str()
             <<"group "<<scenario<<' '<<generation<<'\n'
             <<"metrics "<<t.prepare<<' '<<t.compute_when<<' '<<t.compute_done<<' '<<t.read3<<' '<<t.read5
             <<' '<<t.drops[0]<<' '<<t.drops[1]<<' '<<t.read_eof<<' '<<t.received
             <<' '<<t.read4<<' '<<t.admit<<' '<<t.admit_result<<'\n'
             <<"attempt "<<t.attempt<<'\n'
             <<"perm "<<t.perm_started<<'\n'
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
        const std::string request=argv[4];
        const bool watch_commit=request=="commit_hold" || request=="commit_resume" || request=="commit_stop";
        const std::string scenario=request=="commit_resume" ? "resume" :
                                   request=="commit_stop" ? "resume_hold" : request;
        check(scenario=="commit_hold" || scenario=="cancel" || scenario=="warm" || scenario=="eof" || scenario=="drop_error" ||
              scenario=="resume" || scenario=="resume_hold" || scenario=="resume_split" || scenario=="resume_alloc","scenario");
        check(::setenv("RAYON_NUM_THREADS","2",1)==0,"Rayon configuration");
        std::cout<<"rayon 2\n";
        exercise(argv[2],argv[3],scenario,watch_commit);
    }
    return 0;
}
