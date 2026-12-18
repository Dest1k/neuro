// SPDX-License-Identifier: MIT
// Two real offline Coordinator attempts, with grant only AFTER all holds.
#include "neuro/mining_job.hpp"
#include "neuro/inference_gate.hpp"
#include "proof_worker.hpp"
#include "fixtures/pearl_golden.hpp"
#include "fixtures/proof_golden.hpp"
#include <cp_proof.h>
#include <algorithm>
#include <atomic>
#include <chrono>
#include <cstdlib>
#include <iostream>
#include <sstream>
#include <unistd.h>
namespace {
using namespace neuro;
using namespace neuro::host;
using namespace std::chrono;
using I=std::int64_t;
I ns(){return duration_cast<nanoseconds>(steady_clock::now().time_since_epoch()).count();}
const auto owner=std::this_thread::get_id();
int fd[2],runs=0,drops=0,verifications=0;
I drop_at=0,begin[2]{},end_at[2]{},published[8]{},written[8]{};
std::atomic<bool> ready{false};
void check(bool good,const char* why){if(!good){std::cerr<<why<<"\n";std::_Exit(2);}}
void reclaim(){
    if(!runs)return;
    check(std::this_thread::get_id()==owner && !drops,"reclaim owner or count");
    ++drops;drop_at=ns();
}
void send(int seq,int rate,int trim){
    auto stamp=duration_cast<milliseconds>(system_clock::now().time_since_epoch()).count();
    auto s="NIF1 "+std::to_string(stamp)+" "+std::to_string(seq)+" "+std::to_string(rate)+" "+std::to_string(trim)+"\n";
    published[seq]=ns();
    check(write(fd[1],s.data(),s.size())==ssize_t(s.size()),"write");
    written[seq]=ns();
}
}
extern "C" decltype(cp_proof_verify) __real_cp_proof_verify;
extern "C" int __wrap_cp_proof_verify(const uint8_t* h,size_t hl,const uint8_t* proof,size_t len,
    const uint8_t* target,uint32_t version,char* err,size_t cap){
    int i=verifications++;
    check(i<2 && std::this_thread::get_id()!=owner,"verifier owner");
    begin[i]=ns();if(!i)ready=true;
    int v=__real_cp_proof_verify(h,hl,proof,len,target,version,err,cap);
    end_at[i]=ns();check(!v,"real verification failed");return v;
}
int main(int argc,char** argv){
    alarm(9);
    check(argc==2 && pipe(fd)==0,"init");
    bool v2=std::string(argv[1])=="2";
    check(v2 || std::string(argv[1])=="1","wire");
    std::ostringstream stream;
    std::atomic<int> state;
    std::atomic<std::uint64_t> tiles{0};
    InferenceGate gate({},state,reclaim,&stream,fd[0],v2?&tiles:nullptr,v2?std::string(32,'d'):"");
    gate.enable_proof_service();
    send(1,0,1);check(!gate.admit_prepared() && state==0,"startup");
    auto initial=stream.str();
    send(2,1000,0);
    const auto& g=pearl_golden::fixtures[1];
    Job j;j.header=g.header;j.target=proof_golden::pool_target_be;j.cert_version=g.cert_version;j.shape=g.shape;j.connection=1;
    Coordinator c;
    int pending=3,commits=0;
    ProofWorker worker([&]{
        if(ready && runs==1 && pending<=5){
            const int s=pending++;
            send(s,0,s==5);
            gate.service_proof();
            check(!gate.admit_prepared() && !gate.permitted() && stream.str()==initial &&
                  !tiles && drops==(s==5),"warm transition or admission");
        }else gate.service_proof();
    });
    auto attempt=[&](int i){
        j.job_id=i?"second":"first";
        auto t=c.publish(j);
        auto r=c.run_with_worker(t,pearl_golden::fixed_seed,0,[&](const fullk::Input& x){
            check(runs++==i,"extra entry");
            auto start=gate.begin_compute();
            auto out=fullk::reference(x);
            check(out.transcript.size()==g.transcript_count &&
                std::equal(out.transcript.begin(),out.transcript.end(),g.transcript),"gold");
            gate.finish(start);return out;
        },{},false,[&]{return gate.admit_prepared();},&worker);
        check(r.status==Status::found && r.share && verifications==i+1,"proof result");
        tiles+=fullk::tile_count(j.shape);
        gate.confirm_attempt(true);
        auto sink=[&](const Share& s){check(s.ticket.job->job_id==j.job_id,"wrong job");++commits;return true;};
        check(c.commit(r,sink) && !c.commit(r,sink) && commits==i+1,"commit");
    };
    attempt(0);
    check(pending==6 && drops==1 && drop_at>=written[5] && state==0,"delivery");
    for(int i=4;i<=5;++i){
        check(!gate.admit_prepared() && state==0 &&
            stream.str().find(std::string(v2?"NDRAIN2 ":"NDRAIN1 ")+std::to_string(i)+" ")!=std::string::npos,"missing ACK");
    }
    const auto request_end=ns();
    std::this_thread::sleep_for(milliseconds(170));
    send(6,0,1);check(!gate.admit_prepared() && state==0 && drops==1,"renew");
    std::this_thread::sleep_for(milliseconds(185));
    send(7,1000,0);attempt(1);
    check(drops==1 && tiles==256 && runs==2 && state==1000,"completion");
    for(int i=1;i<=7;++i)std::cout<<"write "<<i<<" "<<published[i]<<" "<<written[i]<<"\n";
    std::cout<<"cycle "<<getpid()<<" "<<begin[0]<<" "<<end_at[0]<<" "<<drop_at<<" "<<request_end
             <<" "<<begin[1]<<" "<<end_at[1]<<" "<<commits<<"\n"<<stream.str();
    close(fd[1]);close(fd[0]);
}
