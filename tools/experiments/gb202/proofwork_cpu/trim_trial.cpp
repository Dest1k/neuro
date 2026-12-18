// SPDX-License-Identifier: MIT
// PROOFTRIM1. A fixed offline Coordinator job, a real proof and a private pipe.
// No pool, journal, socket or GPU. The controller writes from the owner's tick.
#include "neuro/mining_job.hpp"
#include "neuro/inference_gate.hpp"
#include "proof_worker.hpp"
#include "fixtures/pearl_golden.hpp"
#include "fixtures/proof_golden.hpp"
#include <cp_proof.h>
#include <algorithm>
#include <atomic>
#include <chrono>
#include <cstring>
#include <fstream>
#include <iostream>
#include <sstream>
#include <sys/ioctl.h>
#include <sys/syscall.h>
#include <unistd.h>

namespace {
using namespace neuro;
using namespace neuro::host;
using namespace std::chrono;
using I=std::int64_t;
I ns(steady_clock::time_point t=steady_clock::now()){
    return duration_cast<nanoseconds>(t.time_since_epoch()).count();
}
int tid(){return static_cast<int>(syscall(SYS_gettid));}
void check(bool good,const char* msg){
    if (!good) { std::cerr<<"FAIL "<<msg<<'\n'; std::_Exit(2); }
}
const int owner=tid();
int fd[2],startup=0,entries=0,drops=0,dropper=0,reader=0,verifier=0;
I done=0,lease=0,read3=0,read4=0,drop=0,arrived=0,opened=0,v0=0,v1=0;
std::atomic<bool> ready{false};
std::promise<void> release;
bool natural=false;
int verdict=-1;
void reclaim(){
    check(tid()==owner,"wrong reclaim owner");
    if(!entries){++startup;return;}
    check(done && lease && !drops,"reclaim before return or repeated");
    ++drops;dropper=tid();drop=ns();
}
void readback(int f,void* p,ssize_t n){
    if(f!=fd[0] || n<=0)return;
    reader=tid();
    check(reader==owner,"read off owner");
    I at=ns();
    std::string_view s(static_cast<const char*>(p),n);
    if(s.find(" 3 0 0\n")!=s.npos){check(!read3,"duplicate read3");read3=at;}
    if(s.find(" 4 0 1\n")!=s.npos){check(!read4,"duplicate read4");read4=at;}
}
std::string frame(int seq,int rate,int trim){
    auto ms=duration_cast<milliseconds>(system_clock::now().time_since_epoch()).count();
    return "NIF1 "+std::to_string(ms)+" "+std::to_string(seq)+" "+std::to_string(rate)+" "+std::to_string(trim)+"\n";
}
void deliver(const std::string& data,int first,int last){
    auto a=ns();
    check(write(fd[1],data.data(),data.size())==ssize_t(data.size()),"write");
    auto b=ns();
    std::cout<<"write "<<first<<" "<<last<<" "<<a<<" "<<b<<"\n";
}
}
extern "C" ssize_t __real_read(int,void*,size_t);
extern "C" ssize_t __real___read_chk(int,void*,size_t,size_t);
extern "C" ssize_t __wrap_read(int f,void* data,size_t n){
    auto r=__real_read(f,data,n);int err=errno;readback(f,data,r);errno=err;return r;
}
extern "C" ssize_t __wrap___read_chk(int f,void* data,size_t n,size_t cap){
    auto r=__real___read_chk(f,data,n,cap);int err=errno;readback(f,data,r);errno=err;return r;
}
extern "C" void __real__ZN5neuro4host12ComputeLeaseD1Ev(void*);
extern "C" void __wrap__ZN5neuro4host12ComputeLeaseD1Ev(void* p){
    __real__ZN5neuro4host12ComputeLeaseD1Ev(p);
    if(entries && done && !lease && tid()==owner)lease=ns();
}
extern "C" decltype(cp_proof_verify) __real_cp_proof_verify;
extern "C" int __wrap_cp_proof_verify(const uint8_t* h,size_t hl,const uint8_t* proof,size_t len,
    const uint8_t* target,uint32_t version,char* err,size_t cap){
    check(!verifier && len>256 && version==3 && owner!=tid(),"bad verification context");
    verifier=tid();
    auto open=release.get_future();
    arrived=ns();ready=true;
    if(!natural)check(open.wait_for(seconds(3))==std::future_status::ready,"barrier timeout");
    v0=ns();
    verdict=__real_cp_proof_verify(h,hl,proof,len,target,version,err,cap);
    v1=ns();
    return verdict;
}
int main(int argc,char** argv){
    alarm(9);
    check(argc==5,"stage mode gen proof_file");
    const std::string stage=argv[1],mode=argv[2],gen=argv[3];
    const bool before=stage=="before",split=mode.find("split")!=std::string::npos;
    const bool warm=mode=="warm",repeat=mode=="renew";
    natural=mode.find("natural")!=std::string::npos;
    check((before||stage=="after") && pipe(fd)==0,"init");
    std::atomic<int> state;
    std::atomic<std::uint64_t> tiles{0};
    std::atomic<bool> stop{false};
    std::ostringstream stream;
    InferenceGate gate({},state,reclaim,&stream,fd[0],&tiles,gen);
    gate.enable_proof_service();
    deliver(frame(1,0,1),1,1);
    check(!gate.admit_prepared() && state==0 && startup==1,"startup");
    auto initial=stream.str();
    deliver(frame(2,1000,0),2,2);
    const auto& gold=pearl_golden::fixtures[1];
    Job j;
    j.job_id="offline-job";j.header=gold.header;j.target=proof_golden::pool_target_be;
    j.cert_version=gold.cert_version;j.shape=gold.shape;j.connection=1;
    Coordinator c;
    auto ticket=c.publish(j);
    int ticks=0,queued=-1,frozen=0;
    auto tick=[&]{
        check(tid()==owner,"wrong owner");
        if(!ready){gate.service_proof();return;}
        ++ticks;
        if(ticks==1){
            auto s=frame(3,0,0);
            if(!split && !warm){
                s+=frame(4,0,1);
                if(repeat)s+=frame(5,0,1);
                s+=frame(repeat?6:5,600,0);
            }
            deliver(s,3,(split||warm)?3:(repeat?6:5));
        }
        if(split && ticks==2){
            check(read3 && !read4 && !drops,"warm tick");
            auto s=frame(4,0,1);s+=frame(5,600,0);deliver(s,4,5);
        }
        gate.service_proof();
        check(!gate.permitted() && !gate.admit_prepared() && !gate.wait(stop),"admission pending proof");
        check(state==1000 && stream.str()==initial && entries==1 && !tiles,"early event or work");
        if(ticks==(natural?(split?2:1):32)){
            check(ioctl(fd[0],FIONREAD,&queued)==0,"unread count");
            frozen=1;opened=ns();release.set_value();
        }
    };
    Result result;
    {
        ProofWorker worker(tick);
        result=c.run_with_worker(ticket,pearl_golden::fixed_seed,0,[&](const fullk::Input& x){
            check(tid()==owner && !entries++,"duplicate compute");
            auto start=gate.begin_compute();
            auto out=fullk::reference(x);
            done=ns(gate.finish(start));
            check(out.transcript.size()==gold.transcript_count &&
                std::equal(out.transcript.begin(),out.transcript.end(),gold.transcript),"arithmetic gold");
            return out;
        },{},false,[&]{return gate.admit_prepared();},&worker);
    }
    const auto validated=ns();
    check(result.status==Status::found && result.share && verdict==0,"real FFI");
    check(done<=lease && lease<=arrived && read3 && frozen && opened<=validated && v1<=validated,"bad order");
    check(natural || opened<=v0,"barrier did not hold verification");
    check(stream.str()==initial && !tiles && entries==1,"pre-credit");
    const I early=drop;
    tiles=fullk::tile_count(j.shape);
    gate.confirm_attempt(true);
    check(state==0 && stream.str().find("NDRAIN2 3 ")!=std::string::npos,"missing warm ACK");
    int calls=0;
    auto sink=[&](const Share& s){
        ++calls;
        std::ofstream out(argv[4],std::ios::binary);
        out<<s.proof_b64;out.close();return bool(out);
    };
    check(c.commit(result,sink) && !c.commit(result,sink) && calls==1,"one handoff");
    if(!warm){
        check(!gate.admit_prepared() && state==0 && drops==1 && read4,"second hold lost");
        if(repeat)check(!gate.admit_prepared() && state==0 && drops==1,"renewal");
        check(gate.admit_prepared() && state==600,"grant lost");
    }else check(!gate.admit_prepared() && state==0 && drops==0 && !read4,"warm only");
    check(entries==1 && reader==owner && !stream.bad(),"final state");
    if(!natural)check(bool(early)==(!warm&&!before),"wrong early result");
    std::cout<<"trial "<<stage<<" "<<mode<<" "<<gen<<"\n"
        <<"ids "<<owner<<" "<<reader<<" "<<dropper<<" "<<verifier<<"\n"
        <<"times "<<done<<" "<<lease<<" "<<arrived<<" "<<opened<<" "<<v0<<" "<<v1<<" "<<validated
        <<" "<<read3<<" "<<read4<<" "<<drop<<"\n"
        <<"counts "<<ticks<<" "<<queued<<" "<<entries<<" "<<drops<<" "<<verdict<<" "<<tiles
        <<" "<<calls<<" "<<state<<" "<<early<<"\n"<<stream.str();
    close(fd[0]);close(fd[1]);
}
