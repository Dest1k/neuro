// SPDX-License-Identifier: MIT
// PROOFEXIT1. CPU-only in-process tests with the original ScriptPool.
// Test wrappers record calls. Only the private input to verifier #2 is damaged.
#include "fixture.hpp"
#include <cp_proof.h>
#include <array>
#include <cstring>
#include <cstdlib>
#include <sys/ioctl.h>
#include <sys/syscall.h>
#include <unistd.h>
namespace {
using namespace std::chrono;
using I=std::int64_t;
using Clock=steady_clock;
constexpr char scope[]="PROOFEXIT1-offline";
I ns(){return duration_cast<nanoseconds>(Clock::now().time_since_epoch()).count();}
int tid(){return static_cast<int>(syscall(SYS_gettid));}
void check(bool good,const char* why){if(!good){std::cerr<<"FAIL "<<why<<std::endl;std::_Exit(2);}}
template<class F> void until(F ok,const char* why){
    auto deadline=Clock::now()+seconds(5);
    while(!ok() && Clock::now()<deadline)std::this_thread::sleep_for(microseconds(100));
    check(ok(),why);
}
struct Trial {
    std::string mode,gen;
    int ends[2]{-1,-1};
    std::atomic<bool> stop{false},barrier{false},open{false};
    std::atomic<int> calls{0},built{0},checked{0},control_reads{0},drops{0},events{0};
    std::atomic<I> received{0},reclaimed{0},rejected{0},sent{0},closed{0},last_finish{0};
    I hold0{},hold1{},resume{},grant0{},grant1{},joined{},released{},saved{},injected{},poke{},cut{};
    I f0{},f1{},f2{},f3{},resp0{},resp1{},saw_ack{},failure{},inbound_job{},inbound_wrong{};
    int issuer{},verifier{},network{},badrc{},nresp{},response_flag{-1},lost{},finish_fail{},response_fail{};
    int pre_reads{},post_reads{},longest{},owner_drop{},owner_read{};
    std::string proof[2],damaged,wire_line;
    EngineStats stats;
    ScriptPool inner;
    std::array<std::string,8> lines{};
    std::array<I,8> line_times{};
    std::string frame(int seq,int rate,bool trim){
        auto ms=duration_cast<milliseconds>(system_clock::now().time_since_epoch()).count();
        return "NIF1 "+std::to_string(ms)+" "+std::to_string(seq)+" "+std::to_string(rate)+(trim?" 1\n":" 0\n");
    }
    void send(const std::string& data){
        check(::write(ends[1],data.data(),data.size())==ssize_t(data.size()),"command write");
    }
};
Trial t;
struct Capture final:std::stringbuf{
    int sync() override{
        int i=t.events;
        check(i<8,"event overflow");
        t.line_times[i]=ns();t.lines[i]=str();str("");
        check(t.lines[i].size() && t.lines[i].back()=='\n',"bad progress");
        ++t.events;return 0;
    }
};
void drop(){
    if(!t.calls)return;
    check(t.calls==2 && t.barrier && !t.open && tid()==t.issuer,"unexpected reclaim");
    t.owner_drop=tid();++t.drops;t.reclaimed=ns();
}
void readback(int f,void* p,ssize_t n){
    if(f!=t.ends[0] || n<=0)return;
    std::string_view s(static_cast<const char*>(p),n);
    if(s.find(" 3 0 1\n")!=s.npos){
        t.owner_read=tid();++t.control_reads;t.received=ns();
    }
}
// Keep ScriptPool's queues, wake, framing and controlled failure unchanged.
struct Tap final:PoolTransport{
    void connect()override{
        check(!t.network,"unexpected reconnect");t.network=tid();t.inner.connect();
    }
    void close()noexcept override{
        if(!t.closed)t.closed=ns();
        t.inner.close();
    }
    void wake_receive()noexcept override{ t.inner.wake_receive(); }
    void send_line(std::string_view line)override{
        check(tid()==t.network && !t.sent,"double send or foreign writer");
        const bool sub=line.find("mining.submit")!=line.npos;
        if(sub)check(line.find("\"id\":2,")!=line.npos && line.find("plain_proof")!=line.npos &&
            !t.proof[0].empty() && !t.rejected,"wrong proof or request");
        t.inner.send_line(line);
        if(sub){t.wire_line=line;t.sent=ns();}
    }
    std::optional<std::string> recv_line(int ms)override{
        const bool end=t.rejected.load()!=0;
        if(end){
            ++t.post_reads;
            if(ms>t.longest)t.longest=ms;
        }else ++t.pre_reads;
        try{
            auto msg=t.inner.recv_line(ms);
            if(msg && t.sent){
                if(msg->find("mining.notify")!=std::string::npos)t.inbound_job=ns();
                else if(msg->find("\"id\":77")!=std::string::npos)t.inbound_wrong=ns();
                else if(!t.saw_ack)t.saw_ack=ns();
            }
            return msg;
        }catch(...){t.failure=ns();throw;}
    }
};
}
extern "C" ssize_t __real_read(int,void*,size_t);
extern "C" ssize_t __real___read_chk(int,void*,size_t,size_t);
extern "C" ssize_t __wrap_read(int f,void* data,size_t n){
    auto r=__real_read(f,data,n);int e=errno;readback(f,data,r);errno=e;return r;
}
extern "C" ssize_t __wrap___read_chk(int f,void* data,size_t n,size_t cap){
    auto r=__real___read_chk(f,data,n,cap);int e=errno;readback(f,data,r);errno=e;return r;
}
extern "C" decltype(cp_proof_build) __real_cp_proof_build;
extern "C" int __wrap_cp_proof_build(const uint8_t* h,size_t hl,const uint8_t* config,size_t cl,
    const int8_t* a,const int8_t* bt,int m,int n,int k,int rank,int tr,int tc,int layout,
    char* out,size_t cap,char* err,size_t errcap){
    const int i=t.built++;
    check(i<2 && i==t.calls-1 && k==4096 && rank==128 && hl==76,"invalid build");
    if(!i)t.verifier=tid();
    check(tid()==t.verifier && tid()!=t.issuer,"build owner");
    int rc=__real_cp_proof_build(h,hl,config,cl,a,bt,m,n,k,rank,tr,tc,layout,out,cap,err,errcap);
    check(!rc,"real builder failure");t.proof[i]=out;return rc;
}
extern "C" decltype(cp_proof_verify) __real_cp_proof_verify;
extern "C" int __wrap_cp_proof_verify(const uint8_t* h,size_t hl,const uint8_t* proof,size_t len,
    const uint8_t* target,uint32_t version,char* err,size_t cap){
    int i=t.checked++;
    check(i<2 && i==t.calls-1 && tid()==t.verifier && t.proof[i].size()==len && len>256 &&
          !std::memcmp(t.proof[i].data(),proof,len),"verify identity");
    if(!i){
        t.f0=ns();auto r=__real_cp_proof_verify(h,hl,proof,len,target,version,err,cap);t.f1=ns();
        check(r==0,"first verification");return r;
    }
    t.damaged=t.proof[1];
    char& c=t.damaged[len/2];c=c=='A'?'B':'A';
    t.barrier=true;
    until([]{return t.open.load();},"verifier barrier");
    t.f2=ns();
    int r=__real_cp_proof_verify(h,hl,reinterpret_cast<const uint8_t*>(t.damaged.data()),len,target,version,err,cap);
    t.f3=ns();check(r!=0 && err && *err,"no real negative verdict");
    t.badrc=r;t.rejected=ns();return r;
}
extern "C" void __real__ZN5neuro4host11MinerLedger6finishEmjNS0_14AttemptOutcomeE(MinerLedger*,uint64_t,uint32_t,AttemptOutcome);
extern "C" void __wrap__ZN5neuro4host11MinerLedger6finishEmjNS0_14AttemptOutcomeE(MinerLedger* l,uint64_t s,uint32_t i,AttemptOutcome result){
    check(tid()==t.issuer && i<2 && s==1 && result==(i?AttemptOutcome::error:AttemptOutcome::found),"finish identity");
    try{__real__ZN5neuro4host11MinerLedger6finishEmjNS0_14AttemptOutcomeE(l,s,i,result);}
    catch(...){t.finish_fail++;throw;}
    if(i)t.last_finish=ns();
}
extern "C" void __real__ZN5neuro4host11MinerLedger8responseEmjmib(MinerLedger*,uint64_t,uint32_t,uint64_t,int,bool);
extern "C" void __wrap__ZN5neuro4host11MinerLedger8responseEmjmib(MinerLedger* l,uint64_t s,uint32_t i,uint64_t epoch,int req,bool ok){
    check(tid()==t.network && s==1 && !i && epoch==1 && req==2 && !t.nresp++,"response identity");
    t.resp0=ns();t.response_flag=ok;
    try{__real__ZN5neuro4host11MinerLedger8responseEmjmib(l,s,i,epoch,req,ok);}
    catch(...){t.response_fail++;throw;}
    t.resp1=ns();
}

int main(int argc,char** argv){
 alarm(11);
 check(argc>=3,"args");
 std::string cmd=argv[1],file=argv[2];
 MinerLedger ledger(file,scope);
 if(cmd=="init"){std::cout<<ledger.report_json()<<"\n";return 0;}
 if(cmd=="reopen"){
    std::cout<<ledger.report_json()<<"\n";
    auto job=parse_message(notify("proof",easy_target())).job;
    job.shape={128,128};job.connection=1;
    auto p=ledger.claim(job);
    check(p.index==2 && p.series==1,"reused");
    std::cout<<"next "<<p.series<<" "<<p.index<<"\n";return 0;
 }
 check(argc==5 && cmd=="run" && pipe(t.ends)==0,"run");
 t.mode=argv[3]; t.gen=argv[4];auto mode=t.mode;
 Capture capture; std::ostream output(&capture);auto& s=t.stats;
 InferenceGate gate({},s.inference_duty,drop,&output,t.ends[0],&s.tiles,t.gen);
 auto opt=options();opt.gate=&gate;opt.proof_worker=true;opt.recv_timeout_ms=8;
 opt.ack_timeout_ms=mode=="short"?450:5000;
 opt.max_attempts=4;opt.result_queue_cap=1;opt.reserve_group=false;
 const Compute compute=[&](const neuro::fullk::Input& x){
    int i=t.calls++;check(i<2,"extra"); if(!i)t.issuer=tid();
    return neuro::fullk::reference(x);
 };
 t.send(t.frame(1,0,true)); Coordinator coordinator;Tap tap;
 std::thread engine([&]{run_miner(coordinator,ledger,tap,compute,opt,t.stop,s); t.joined=ns();});
 until([&]{return t.events==1&&s.inference_duty==0 && s.connections==1;},"startup");
 t.inner.push(notify("proof",easy_target()));until([&]{return s.jobs==1;},"job");
 t.send(t.frame(2,1000,false));
 until([&]{return t.barrier && t.sent && s.submits==1;},"proof two");
 t.hold0=ns();t.send(t.frame(3,0,true));t.hold1=ns();
 until([]{return t.reclaimed&&t.received;},"hold");
 check(t.events==2 && t.calls==2 && s.attempts==1,"pre");
 fs::copy_file(file,file+".pending");
 if(mode=="store_finish")fs::create_directory(file+".next");
 t.released=ns();t.open=true;until([]{return t.rejected>0;},"bad proof");
 const auto due=Clock::time_point(nanoseconds(t.rejected.load()))+milliseconds(65);
 if(mode=="store_reply"){
   until([]{return t.last_finish>0;},"second finish");
   fs::create_directory(file+".next");
 }
 until([]{return t.stop.load();},"no stop");
 auto grant=t.frame(4,1000,false);t.poke=ns();t.send(grant);
 if(mode!="store_finish" && mode!="silent" && mode!="short"){
   std::this_thread::sleep_until(due);
   t.cut=ns();
   if(!t.closed){
     t.injected=ns();
     if(mode=="loss"){t.inner.fail_once();t.inner.wake_receive();}
     else {
       if(mode=="noise"){t.inner.push(notify("bad",easy_target()));t.inner.push(R"({"id":77,"result":true})");}
       t.inner.push(mode=="reject"?R"({"id":2,"result":false})":R"({"id":2,"result":true})");
       if(mode=="noise")t.inner.push(R"({"id":2,"result":true})");
     }
   }
 }
 engine.join();
 int bytes=0;check(ioctl(t.ends[0],FIONREAD,&bytes)==0 && bytes==int(grant.size()),"consumed new grant");
 std::cout<<"events "<<t.events<<"\n";
 for(int i=0;i<t.events;i++)std::cout<<t.line_times[i]<<" "<<t.lines[i];
 std::cout<<"stats "<<s.fatal<<" "<<s.inference_duty<<" "<<s.attempts<<" "<<s.tiles<<" "<<s.submits<<" "<<s.accepted<<" "<<s.rejected<<" "<<s.unknown<<" "<<s.jobs<<" "<<s.connections<<" "<<s.unmatched_responses<<" "<<ledger.healthy()<<"\n"
 <<"owners "<<t.issuer<<" "<<t.verifier<<" "<<t.network<<" "<<t.owner_drop<<" "<<t.owner_read<<"\n"
 <<"trial "<<t.calls<<" "<<t.built<<" "<<t.checked<<" "<<t.control_reads<<" "<<t.drops<<" "<<t.badrc<<" "<<t.nresp<<" "<<t.response_flag<<" "<<t.finish_fail<<" "<<t.response_fail<<" "<<bytes<<"\n"
 <<"clock "<<t.f0<<" "<<t.f1<<" "<<t.sent<<" "<<t.hold0<<" "<<t.hold1<<" "<<t.received<<" "<<t.reclaimed<<" "<<t.released<<" "<<t.f2<<" "<<t.f3<<" "<<t.rejected<<" "<<t.last_finish<<" "<<t.poke<<" "<<t.cut<<" "<<t.injected<<" "<<t.inbound_job<<" "<<t.inbound_wrong<<" "<<t.saw_ack<<" "<<t.resp0<<" "<<t.resp1<<" "<<t.failure<<" "<<t.closed<<" "<<t.joined<<"\n"
 <<"reads "<<t.pre_reads<<" "<<t.post_reads<<" "<<t.longest<<"\n"
 <<"error "<<s.last_error<<std::endl;
 for(int i=0;i<2;++i)std::ofstream(file+".proof"+std::to_string(i))<<t.proof[i];
 std::ofstream(file+".wire")<<t.wire_line;
 std::ofstream(file+".damaged")<<t.damaged;
 check(s.fatal && s.submits==1 && t.events==2 && s.jobs==1 && t.calls==2 && t.drops==1 && t.control_reads==1 && s.inference_duty<0,"post");
}
