// SPDX-License-Identifier: MIT
// Additional controls for the new contract, no synthetic success through Coordinator.
#include "neuro/inference_gate.hpp"
#include "proof_worker.hpp"
#include <atomic>
#include <chrono>
#include <iostream>
#include <sstream>
#include <stdexcept>
#include <thread>
#include <unistd.h>
namespace {
using namespace std::chrono;
using namespace neuro::host;
void require(bool ok,const char* msg){if(!ok)throw std::runtime_error(msg);}
int ends[2],drops;
bool close_in_drop;
void drop(){
    if(++drops==2 && close_in_drop){
        require(close(ends[1])==0,"close");
        ends[1]=-1;
    }
}
void send(int seq,int rate,bool trim) {
    auto ms=duration_cast<milliseconds>(system_clock::now().time_since_epoch()).count();
    auto s="NIF1 "+std::to_string(ms)+" "+std::to_string(seq)+" "+std::to_string(rate)+(trim?" 1\n":" 0\n");
    require(write(ends[1],s.data(),s.size())==ssize_t(s.size()),"write");
}
void gate_test(int scenario){
    drops=0;close_in_drop=scenario==1;
    require(pipe(ends)==0,"pipe");
    std::ostringstream sink;
    std::atomic<int> state;
    std::atomic<std::uint64_t> tiles{0};
    std::atomic<bool> stop{false};
    InferenceGate gate({},state,drop,&sink,ends[0],&tiles,std::string(32,'c'));
    gate.enable_proof_service();
    bool refused=false;
    try{gate.service_proof();}catch(const std::logic_error&){refused=true;}
    require(refused,"unguarded service");
    send(1,0,true);send(2,1000,false);
    require(!gate.admit_prepared() && state==0 && gate.admit_prepared() && state==1000,"grant");
    auto begin=gate.begin_compute();
    refused=false;
    try{gate.service_proof();}catch(const std::logic_error&){refused=true;}
    require(refused,"service inside computation");
    gate.finish(begin);
    require(!gate.permitted() && !gate.admit_prepared() && !gate.wait(stop),"admitted before verdict");
    const auto init=sink.str();
    gate.service_proof();
    send(3,0,true);
    if(scenario==0) {
        gate.service_proof();
        require(!gate.permitted() && !gate.admit_prepared() && !gate.wait(stop),"admitted pending hold");
        send(4,1000,false);
        gate.service_proof();
        require(sink.str()==init && !tiles && state==1000 && drops==2,"premature credit");
    } else if(scenario==2) {
        // The last tick saw an empty pipe. Complete HOLD and HUP now coexist.
        require(close(ends[1])==0,"late close");
        ends[1]=-1;
    }
    tiles=128;
    gate.confirm_attempt(true);
    const auto out=sink.str();
    require(out.find("NRESUME1 2 ")==init.size(),"first resume");
    if(scenario==0) {
        require(state==0 && out.find("NDRAIN2 3 ")!=std::string::npos && drops==2,"deferred ack");
        require(gate.admit_prepared() && state==1000,"lost grant behind hold");
    }else{
        require(state==-1 && out.find("NDRAIN2 3 ")==std::string::npos &&
                out.find("NPIPE1 CLOSED ")!=std::string::npos && !gate.admit_prepared() &&
                sink.str()==out && drops==2,"late HUP ack or duplicated close");
    }
    close(ends[0]);if(ends[1]>=0)close(ends[1]);
}
void slot_test(){
    ProofWorker* ptr=nullptr;
    auto id=std::this_thread::get_id();
    bool nested=false;
    std::atomic<bool> finished{false};
    {
        ProofWorker worker([&]{
            require(std::this_thread::get_id()==id,"wrong service owner");
            try{ptr->call([]{return 11;});}catch(const std::logic_error&){nested=true;}
            throw std::runtime_error("controlled service error");
        });
        ptr=&worker;
        int value=worker.call([&]{
            require(std::this_thread::get_id()!=id,"no worker");
            std::this_thread::sleep_for(milliseconds(4));
            finished=true;
            return 7;
        });
        require(value==7 && finished && nested && worker.control_error(),"stage abandoned or nested");
        bool threw=false;
        try{worker.call([]()->int{throw std::runtime_error("worker error");});}
        catch(const std::runtime_error& ex){threw=std::string(ex.what())=="worker error";}
        require(threw,"worker error suppressed by control");
    }
}
}
int main(){
    alarm(5);
    std::atomic<int> state{-1};
    InferenceGate disabled({},state);
    bool refused=false;
    try { disabled.abort_proof(); } catch(const std::logic_error&) { refused=true; }
    require(refused,"unguarded abort");
    refused=false;
    try { disabled.enable_proof_service(); } catch(const std::invalid_argument&) { refused=true; }
    require(refused,"service allowed without a drain pipe");
    gate_test(0);std::cout<<"pending hold blocks admission, queued grant preserved\n";
    gate_test(1);std::cout<<"EOF during reclaim suppresses ACK\n";
    gate_test(2);std::cout<<"HOLD and EOF after final tick suppress ACK\n";
    slot_test();std::cout<<"single slot, reentry denied, combined errors and join ok\n";
}
