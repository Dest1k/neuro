// SPDX-License-Identifier: MIT
// Measure the existing single-attempt admission path on synthetic small panels.
#include "fixture.hpp"
#include <algorithm>
#include <cerrno>
#include <chrono>
#include <cstdint>
#include <iostream>
#include <memory>
#include <string>
#include <vector>
#include <unistd.h>

namespace {
using namespace std::chrono;
using I=std::int64_t;
using Clock=steady_clock;
I ns(Clock::time_point t=Clock::now()){return duration_cast<nanoseconds>(t.time_since_epoch()).count();}
void check(bool good,const char* why){if(!good){std::cerr<<"FAIL "<<why<<std::endl;std::_Exit(2);}}

struct Measure {
    enum class Mode { base, lease, quiet, periodic } mode;
    bool timed = true;
    int tap[2]{-1,-1};
    I reads_zero=0,reads_actual=0,commands=0,commands_ns=0,drops=0;
    I total_ns=0,control_ns=0,control_calls=0,compute_calls=0,last_index=-1;
    std::vector<I> total_samples,control_samples;
    std::atomic<int> duty{0};
    std::atomic<std::uint64_t> tiles{0};
    std::unique_ptr<neuro::host::InferenceGate> gate;
    std::ostringstream events;
};
Measure* active=nullptr;
void observe_read(int fd,const void*,ssize_t n){
    if(!active || fd!=active->tap[0])return;
    if(n>0)++active->reads_actual;
    else if(n<0 && (errno==EAGAIN || errno==EWOULDBLOCK))++active->reads_zero;
    else check(false,"unexpected control read");
}
void drop(){++active->drops;}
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
namespace {
I percentile(std::vector<I> values,double fraction){
    if(values.empty())return 0;
    std::sort(values.begin(),values.end());
    return values[static_cast<std::size_t>(fraction*values.size())];
}
void send(Measure& m,int seq,bool record,bool trim=false,int rate=1000){
    const auto start=ns();
    const auto ms=duration_cast<milliseconds>(system_clock::now().time_since_epoch()).count();
    const std::string line="NIF1 "+std::to_string(ms)+" "+std::to_string(seq)+" "+std::to_string(rate)+(trim?" 1\n":" 0\n");
    check(::write(m.tap[1],line.data(),line.size())==ssize_t(line.size()),"grant write");
    if(record){
        ++m.commands;
        m.commands_ns+=ns()-start;
    }
}
void run(Measure& m){
    check(::pipe(m.tap)==0,"pipe");
    m.gate=std::make_unique<neuro::host::InferenceGate>(
        std::filesystem::path{},m.duty,drop,&m.events,m.tap[0],&m.tiles,"99999999999999999999999999999999");
    m.total_samples.reserve(4096);
    m.control_samples.reserve(4096);
    active=&m;
    send(m,1,false,true,0);
    m.gate->service_control();
    send(m,2,false);
    const std::string text=notify("proof",easy_target());
    neuro::host::Seed seed{};
    for(int series=0;series<66;++series){
        const bool record=series>=2;
        if(series==2){
            m.reads_zero=m.reads_actual=m.commands_ns=m.drops=0;
        }
        if(m.mode==Measure::Mode::periodic || series==2)
            send(m,m.mode==Measure::Mode::periodic?series+3:3,record);
        neuro::host::Coordinator coordinator;
        auto job=parse_message(text).job;
        job.connection=1;
        if(series>0)coordinator.invalidate();
        const auto ticket=coordinator.publish(job);
        const bool gated=m.mode==Measure::Mode::quiet || m.mode==Measure::Mode::periodic;
        neuro::host::Compute compute=[&](const neuro::fullk::Input& input){
            if(record){
                check(input.signal_attempt==m.compute_calls%64,"attempt order");
                ++m.compute_calls;
                m.last_index=input.signal_attempt;
            }
            const auto begin=gated?m.gate->begin_compute():Clock::time_point{};
            neuro::fullk::Result result;
            result.jackpot_evaluated=true;
            result.jackpot_hit=false;
            if(gated)(void)m.gate->finish(begin);
            return result;
        };
        for(std::uint32_t index=0;index<64;++index){
            const bool has_callback=m.mode!=Measure::Mode::base;
            const std::function<bool()> allow=has_callback?std::function<bool()>([&]{
                const auto start=m.timed?ns():0;
                const bool admitted=m.mode==Measure::Mode::lease || m.gate->admit_prepared();
                if(record){
                    ++m.control_calls;
                    if(!m.timed)return admitted;
                    const auto elapsed=ns()-start;
                    m.control_ns+=elapsed;
                    m.control_samples.push_back(elapsed);
                }
                return admitted;
            }):std::function<bool()>{};
            const auto start=ns();
            const auto result=coordinator.run_attempt(ticket,seed,index,compute,{},true,allow);
            if(result.status!=neuro::host::Status::miss)
                std::cerr<<"STATUS "<<series<<' '<<index<<' '<<result.error<<'\n';
            check(result.status==neuro::host::Status::miss,"attempt cancelled or failed");
            if(gated)m.gate->confirm_attempt(false);
            const auto elapsed=ns()-start;
            if(record){
                m.total_ns+=elapsed;
                m.total_samples.push_back(elapsed);
            }
        }
    }
    active=nullptr;
    for(int fd:m.tap)check(::close(fd)==0,"pipe close");
}
void print(const Measure& m){
    std::cout<<"{\"variant\":";
    switch(m.mode){
        case Measure::Mode::base:std::cout<<"\"base\"";break;
        case Measure::Mode::lease:std::cout<<"\"lease\"";break;
        case Measure::Mode::quiet:std::cout<<"\"quiet\"";break;
        case Measure::Mode::periodic:std::cout<<"\"periodic\"";break;
    }
    std::cout<<",\"attempts\":"<<m.compute_calls
             <<",\"series\":64,\"last_index\":"<<m.last_index
             <<",\"total_ns\":"<<m.total_ns
             <<",\"control_ns\":"<<m.control_ns
             <<",\"control_calls\":"<<m.control_calls
             <<",\"read_zero\":"<<m.reads_zero
             <<",\"read_actual\":"<<m.reads_actual
             <<",\"commands\":"<<m.commands
             <<",\"commands_ns\":"<<m.commands_ns
             <<",\"drops\":"<<m.drops
             <<",\"median_total_ns\":"<<percentile(m.total_samples,0.5)
             <<",\"p95_total_ns\":"<<percentile(m.total_samples,0.95)
             <<",\"median_control_ns\":"<<percentile(m.control_samples,0.5)
             <<",\"p95_control_ns\":"<<percentile(m.control_samples,0.95)
             <<",\"events\":";
    const std::string events=m.events.str();
    std::cout<<'"';
    for(const char c:events){
        if(c=='\\' || c=='"')std::cout<<'\\'<<c;
        else if(c=='\n')std::cout<<"\\n";
        else std::cout<<c;
    }
    std::cout<<"\"}\n";
}
}
int main(int argc,char** argv){
    alarm(120);
    check(argc==2 || (argc==3 && std::string(argv[2])=="--outer-only"),
          "usage: pipecpu9_probe base|lease|quiet|periodic [--outer-only]");
    const std::string mode=argv[1];
    Measure m;
    m.timed=argc==2;
    if(mode=="base")m.mode=Measure::Mode::base;
    else if(mode=="lease")m.mode=Measure::Mode::lease;
    else if(mode=="quiet")m.mode=Measure::Mode::quiet;
    else if(mode=="periodic")m.mode=Measure::Mode::periodic;
    else check(false,"mode");
    run(m);
    check(m.compute_calls==4096 && m.last_index==63,"series accounting");
    if(m.mode==Measure::Mode::base)check(m.control_calls==0 && m.control_ns==0,"base callback");
    else check(m.control_calls==4096,"callback accounting");
    if(m.mode==Measure::Mode::periodic)check(m.commands==64,"periodic grant accounting");
    else check(m.commands==1,"quiet grant accounting");
    check(m.total_samples.size()==4096 && m.control_samples.size()==
          static_cast<std::size_t>(m.timed?m.control_calls:0),"sample coverage");
    print(m);
    return 0;
}
