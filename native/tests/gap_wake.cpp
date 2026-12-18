// SPDX-License-Identifier: MIT
// One issuer, one synthetic NIF1 writer. No CUDA, jobs, pool or model.
#include "neuro/inference_gate.hpp"
#include <ext/stdio_filebuf.h>
#include <sys/resource.h>
#include <unistd.h>
#include <poll.h>
#include <time.h>
#include <array>
#include <cstdlib>
#include <chrono>
#include <cstdint>
#include <iostream>
#include <sstream>
#include <string>
#include <thread>
#include <vector>

using namespace std::chrono;
using namespace neuro::host;
using Clock=steady_clock;
using I=std::int64_t;
static_assert(Clock::is_steady);
static I ns(Clock::time_point t=Clock::now()) { return duration_cast<nanoseconds>(t.time_since_epoch()).count(); }
static void check(bool ok, const char* text) {
    if (!ok) { std::cerr<<"FAIL "<<text<<'\n'; std::_Exit(2); }
}
static I cpu() {
    timespec v{};
    check(clock_gettime(CLOCK_THREAD_CPUTIME_ID,&v)==0,"cpu clock");
    return v.tv_sec*1'000'000'000LL+v.tv_nsec;
}
static rusage usage() {
    rusage v{};
    check(getrusage(RUSAGE_THREAD,&v)==0,"rusage");
    return v;
}
struct Pipe {
    int fd[2];
    Pipe() { check(pipe(fd)==0,"pipe"); }
    void end() { if (fd[1]>=0) { close(fd[1]); fd[1]=-1; } }
    ~Pipe() { close(fd[0]); end(); }
    void put(const std::string& data) const {
        check(write(fd[1],data.data(),data.size())==ssize_t(data.size()),"command write");
    }
    void hold_barrier() const {
        pollfd p{fd[0],POLLIN,0};
        check(poll(&p,1,1000)==1 && (p.revents&POLLIN),"re-HOLD barrier");
    }
};
static std::string frame(int seq,int rate,int age=0) {
    auto wall=duration_cast<milliseconds>(system_clock::now().time_since_epoch()).count()-age;
    return "NIF1 "+std::to_string(wall)+" "+std::to_string(seq)+" "+std::to_string(rate)
        +(seq==1?" 1\n":" 0\n");
}
struct Command {
    I before=0,after=0;
    std::string bytes;
    void publish(const Pipe& p,int seq,int rate) {
        bytes=frame(seq,rate);
        before=ns();
        p.put(bytes);
        after=ns();
    }
};
struct Attempt {
    int phase=0;
    I deadline=0,enter=0,exit=0,admit_before=0,admit_after=0,read_ns=0,submit=0,done=0,wait_cpu=0;
};
constexpr int warm=5, measured=50, count=warm+measured;
static void batch(int pair, const std::string& gen) {
    // All raw publication data are writer-owned. No cross-thread inspection before join.
    Pipe commands, events;
    __gnu_cxx::stdio_filebuf<char> buf(dup(events.fd[1]),std::ios::out);
    std::ostream out(&buf);
    std::atomic<int> state{-2};
    std::atomic<bool> stop{false};
    std::atomic<std::uint64_t> tiles{0};
    InferenceGate gate({},state,nullptr,&out,commands.fd[0],&tiles,gen);
    std::array<Attempt,count> attempts{};
    std::array<Command,2*count+1> writes{};
    std::array<std::string,2*count+1> wire{};
    const int offsets[5]={200,800,1400,2000,2600};
    for (int i=0;i<count;++i) attempts[i].phase=offsets[(3*(i%5)+i/5+pair)%5];
    std::thread writer([&]{
        writes[0].publish(commands,1,0);
        for (int i=0;i<=2*count;++i) {
            // One line per flush. The next one requires a command from this reader.
            char data[512];
            auto n=read(events.fd[0],data,sizeof data);
            check(n>0 && data[n-1]=='\n',"event pipe");
            wire[i].assign(data,n);
            std::istringstream row(wire[i]);
            std::string tag;
            int seq=0;
            row>>tag>>seq;
            check(seq==i+1,"event sequence");
            if (i%2==0) {
                I seen,a,s,d,ack;
                check(tag=="NDRAIN2" && bool(row>>seen>>a>>s>>d>>ack),"ack");
                if (i==2*count) break;
                const auto target=Clock::time_point(nanoseconds(ack))+microseconds(attempts[i/2].phase);
                std::this_thread::sleep_until(target);
                writes[i+1].publish(commands,i+2,1000);
            } else {
                check(tag=="NRESUME1","resume");
                writes[i+1].publish(commands,i+2,0);
            }
        }
    });
    I wall_start=0,cpu_start=0;
    rusage start{};
    for (int i=0;i<=count;++i) {
        // This barrier is only for the repeat zero after the completed callback.
        // No out-of-band signal or read on the timed HOLD -> grant path.
        commands.hold_barrier();
        check(!gate.admit_prepared() && state==0,"HOLD was not applied");
        if (i==count) break;
        if (i==warm) { start=usage(); wall_start=ns(); cpu_start=cpu(); }
        auto& a=attempts[i];
        a.deadline=ns(gate.control_deadline(Clock::now()+seconds(1)));
        auto pre_cpu=cpu();
        a.enter=ns();
        const bool ok=gate.wait(stop);
        a.exit=ns();
        a.wait_cpu=cpu()-pre_cpu;
        check(ok && state==1000,"wait did not return fresh grant");
        a.admit_before=ns();
        const bool admitted=gate.admit_prepared(&a.read_ns);
        a.admit_after=ns();
        check(admitted && state==1000,"final admission");
        const auto begin=gate.begin_compute();
        a.submit=ns(begin);
        volatile unsigned visited=0;
        for (int r=0;r<1536;r+=8)
            for (int c=0;c<5120;c+=16) ++visited;
        a.done=ns(gate.finish(begin));
        check(visited==61440,"short grid");
        tiles.fetch_add(visited);
        gate.confirm_attempt(false);
    }
    const auto cpu_time=cpu()-cpu_start,elapsed=ns()-wall_start;
    auto end=usage();
    writer.join();
    check(tiles==count*61440ULL && state==0,"final hold");
    std::cout<<"group "<<pair<<' '<<gen<<' '<<warm<<' '<<measured<<' '<<elapsed<<' '<<cpu_time
             <<' '<<end.ru_nvcsw-start.ru_nvcsw<<' '<<end.ru_nivcsw-start.ru_nivcsw<<'\n';
    for (int i=0;i<=2*count;++i) {
        const auto& w=writes[i];
        std::cout<<"write "<<w.before<<' '<<w.after<<' '<<w.bytes<<wire[i];
        if (i%2) {
            const auto& a=attempts[i/2];
            std::cout<<"attempt "<<i/2<<' '<<a.phase<<' '<<a.deadline<<' '<<a.enter<<' '<<a.exit<<' '
                     <<a.admit_before<<' '<<a.admit_after<<' '<<a.read_ns<<' '<<a.submit<<' '<<a.done
                     <<' '<<a.wait_cpu<<'\n';
        }
    }
}

static void quiet(bool eof) {
    Pipe p;
    std::atomic<int> state{-2};
    std::atomic<bool> stop{false};
    std::ostringstream events;
    InferenceGate gate({},state,nullptr,&events,p.fd[0]);
    p.put(frame(1,0));
    check(!gate.admit_prepared() && state==0,"initial quiet hold");
    I at=0,stopped=0;
    std::thread signal([&]{
        std::this_thread::sleep_for(8ms);
        at=ns();
        if (eof) p.end();
        std::this_thread::sleep_for(160ms);
        stopped=ns();
        stop.store(true);
    });
    const auto initial=usage();
    const auto c=cpu(),begin=ns();
    bool returned=gate.wait(stop);
    const auto end=ns(),cost=cpu()-c;
    const auto final=usage();
    signal.join();
    check(!returned && state==(eof?-1:0) && stopped<=end,"quiet wait returned work");
    auto raw=events.str();
    auto pos=raw.find("NPIPE1 CLOSED ");
    check((pos!=std::string::npos)==eof && (!eof || pos==raw.rfind("NPIPE1 CLOSED ")),"closure count");
    check(!gate.admit_prepared() && events.str()==raw,"extra event after stop");
    std::cout<<"quiet "<<eof<<' '<<begin<<' '<<at<<' '<<stopped<<' '<<end<<' '<<cost<<' '
             <<final.ru_nvcsw-initial.ru_nvcsw<<' '<<final.ru_nivcsw-initial.ru_nivcsw<<' '<<state<<'\n'<<raw;
}

static void controls() {
    std::atomic<bool> stop{false};
    for (int mode=0;mode<5;++mode) {
        Pipe p;
        std::atomic<int> state{-2};
        std::ostringstream log;
        InferenceGate gate({},state,nullptr,&log,p.fd[0]);
        p.put(frame(1,0));
        check(!gate.admit_prepared() && state==0,"control initial HOLD");
        if (mode==0) {
            p.put(frame(2,1000));
            check(gate.wait(stop),"initial grant");
            p.put(frame(3,0));
            check(!gate.admit_prepared() && state==0,"revocation during preparation");
        } else if (mode==1) {
            auto a=frame(2,1000), b=frame(3,0), c=frame(4,1000);
            p.put(a+b+c);
            check(gate.wait(stop) && state==1000,"queued grant");
            check(log.str().find("NDRAIN1 3 ")!=std::string::npos,"HOLD priority");
            check(gate.admit_prepared(),"buffered grant not available");
        } else {
            if (mode==2) { p.put(frame(2,1000)); p.end(); }
            if (mode==3) p.put("NIF1 invalid\n");
            if (mode==4) {
                std::this_thread::sleep_for(6ms);
                p.put(frame(2,1000,4)); // valid, then revoke in the same read
                p.put(frame(3,0));
            }
            std::thread timer([&]{std::this_thread::sleep_for(24ms);stop.store(true);});
            bool ok=gate.wait(stop);
            timer.join();
            check(!ok && state==(mode==4?0:-1),"unintended launch");
            stop.store(false);
        }
        check(log.str().find("NRESUME1")==std::string::npos,"invented completion");
        std::cout<<"control "<<mode<<' '<<state<<'\n'<<log.str();
    }
}
int main(int argc,char** argv) {
    alarm(4);
    check(argc==2 || argc==3,"arguments");
    std::string arg=argv[1];
    if (arg=="hold" || arg=="eof") quiet(arg=="eof");
    else if (arg=="controls") controls();
    else {check(argc==3,"need generation"); batch(std::stoi(arg),argv[2]);}
    return std::cout?0:1;
}
