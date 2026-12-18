// SPDX-License-Identifier: MIT
// Fixed synthetic command tape. One Linux CPU issuer, no inference or device access.
#include "neuro/inference_gate.hpp"
#include <ext/stdio_filebuf.h>
#include <unistd.h>
#include <chrono>
#include <iostream>
#include <stdexcept>
#include <string>
#include <thread>

using namespace std::chrono;
using namespace neuro::host;
using Clock = steady_clock;
static auto ns() { return duration_cast<nanoseconds>(Clock::now().time_since_epoch()).count(); }
static void check(bool ok) { if (!ok) throw std::runtime_error("invalid CPU capture"); }

int main(int argc, char** argv) {
    check(argc==3);
    const bool complete = std::string(argv[2])=="done";
    check(complete || std::string(argv[2])=="grant");
    int cmd[2], wire[2];
    check(pipe(cmd)==0 && pipe(wire)==0);
    __gnu_cxx::stdio_filebuf<char> buf(wire[1], std::ios::out);
    std::ostream out(&buf);
    std::atomic<int> state{-2};
    std::atomic<std::uint64_t> tiles{0};
    InferenceGate gate({},state,nullptr,&out,cmd[0],&tiles,argv[1]);
    std::cerr<<"pid "<<getpid()<<'\n';
    int seq=0, offset=0;
    auto receive=[&](const std::string& prefix) {
        char data[512];
        const auto n=read(wire[0],data,sizeof data);
        const auto received=ns();
        check(n>0 && data[n-1]=='\n' && std::string(data,n).rfind(prefix,0)==0);
        std::cout.write(data,n);
        offset+=int(n);
        return received;
    };
    auto sample=[&] {
        check(write_progress_sample(out,tiles,state));
        receive("NPROG1 ");
    };
    auto frame=[&](const char* reason,int duty,bool work=false) {
        const auto start=ns();
        const auto ms=duration_cast<milliseconds>(system_clock::now().time_since_epoch()).count();
        ++seq;
        const auto line="NIF1 "+std::to_string(ms)+" "+std::to_string(seq)+" "+
                        std::to_string(duty)+(seq==1?" 1\n":" 0\n");
        const auto before=ns();
        check(write(cmd[1],line.data(),line.size())==ssize_t(line.size()));
        const auto after=ns();
        const auto end=ns();
        check(gate.admit_prepared()==(duty>0) && state==duty);
        std::int64_t read_ns=0;
        if (!duty) read_ns=receive("NDRAIN2 "+std::to_string(seq)+" ");
        if (work) {
            const auto begin=gate.begin_compute();
            volatile unsigned visited=0;
            for (int i=0;i<1536;i+=8)
                for (int j=0;j<5120;j+=16) ++visited;
            gate.finish(begin);
            check(visited==61440);
            tiles.fetch_add(visited);
            gate.confirm_attempt(false);
            receive("NRESUME1 "+std::to_string(seq)+" ");
        }
        std::cerr<<"frame "<<reason<<' '<<seq<<' '<<duty<<' '<<start<<' '<<before<<' '
                 <<after<<' '<<end<<' '<<read_ns<<' '<<offset<<'\n';
        sample();
    };
    auto request=[&] {
        std::cerr<<"arrive "<<ns()<<'\n';
        frame("request",0);
        std::this_thread::sleep_for(8ms);
        sample();
        std::cerr<<"end "<<ns()<<'\n';
    };
    frame("startup",0);
    frame("warmup",1000,true);
    for (int i=0;i<2;++i) {
        request();
        std::this_thread::sleep_for(60ms);
        frame("idle-check",0);
        std::this_thread::sleep_for(60ms);
    }
    request();
    for (int i=0;i<6;++i) {
        frame("idle-check",0);
        std::this_thread::sleep_for(60ms);
    }
    frame("idle",1000,complete);
    std::this_thread::sleep_for(12ms);
    sample();
    request(); // closes the preceding interval, starts a right-censored one
    sample();
    std::cerr<<"through "<<ns()<<'\n';
    check(tiles==(complete?122880u:61440u) && state==0 && std::cout && std::cerr);
}
