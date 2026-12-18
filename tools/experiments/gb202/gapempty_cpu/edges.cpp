// SPDX-License-Identifier: MIT
// Test-only link wrappers. Real anonymous nonblocking pipes. A deterministic
// clock models preemption between poll and cache validation, without a writer thread.
#include "neuro/inference_gate.hpp"
#include <cerrno>
#include <chrono>
#include <cstdlib>
#include <iostream>
#include <poll.h>
#include <sstream>
#include <string>
#include <unistd.h>
using namespace std::chrono;
using namespace neuro::host;
namespace {
constexpr long epoch=1000000, origin=500000;
long wall,mono;
int polls,reads,watched,writer,flags;
enum Fault { none, interrupted, poll_error, read_error, cache_end, expires, forward_wall,
             backward_wall, just_late } fault;
std::atomic<bool> stop{false};
bool armed=false;
void reclaim(){if (armed) stop.store(true);}
void check(bool good,const char* why) {
    if (!good) { std::cerr<<"FAIL "<<why<<std::endl; std::_Exit(2); }
}
std::string frame(int seq,int rate,int age=0) {
    return "NIF1 "+std::to_string(wall-age)+" "+std::to_string(seq)+" "+
           std::to_string(rate)+(rate?" 0\n":" 1\n");
}
void send_frame(const std::string& str) {
    check(::write(writer,str.data(),str.size())==ssize_t(str.size()),"pipe write");
}
}
extern "C" steady_clock::time_point __wrap__ZNSt6chrono3_V212steady_clock3nowEv() {
    return steady_clock::time_point(milliseconds(mono));
}
extern "C" system_clock::time_point __wrap__ZNSt6chrono3_V212system_clock3nowEv() {
    return system_clock::time_point(milliseconds(wall));
}
extern "C" int __real_poll(pollfd*,nfds_t,int);
extern "C" int __wrap_poll(pollfd* p,nfds_t n,int timeout) {
    check(n==1 && p->fd==watched && p->events==POLLIN && timeout==0,"poll arguments");
    check(++polls==1,"probe not one-shot");
    if (fault==interrupted || fault==poll_error) {
        errno=fault==interrupted?EINTR:EIO;
        return -1;
    }
    const int rc=__real_poll(p,n,timeout);
    flags=p->revents;
    if (fault>=cache_end) check(rc==0,"expected empty");
    if (fault==cache_end) {mono+=3; send_frame(frame(3,0));}
    if (fault==expires) ++mono;
    if (fault==forward_wall) wall+=350;
    if (fault==backward_wall) --wall;
    if (fault==just_late) send_frame(frame(3,0));
    return rc;
}
extern "C" ssize_t __real_read(int,void*,size_t);
extern "C" ssize_t __real___read_chk(int,void*,size_t,size_t);
static bool fail_read(int fd) {
    if (fd!=watched) return false;
    ++reads;
    if (fault!=read_error) return false;
    errno=EIO;
    return true;
}
extern "C" ssize_t __wrap_read(int fd,void* data,size_t n) {
    return fail_read(fd)?-1:__real_read(fd,data,n);
}
extern "C" ssize_t __wrap___read_chk(int fd,void* data,size_t n,size_t cap) {
    return fail_read(fd)?-1:__real___read_chk(fd,data,n,cap);
}
namespace {
void exercise(const std::string& name,Fault inject=none) {
    wall=epoch; mono=origin; fault=none; armed=false; stop.store(false);
    polls=reads=flags=0;
    int ends[2];
    check(pipe(ends)==0,"pipe");
    watched=ends[0]; writer=ends[1];
    std::ostringstream events;
    std::atomic<int> state{-2};
    std::atomic<std::uint64_t> tiles{0};
    InferenceGate gate({},state,reclaim,&events,watched,&tiles,std::string(32,'b'));
    const auto deadline=[&]{return gate.control_deadline(steady_clock::time_point::max());};
    const int age=inject==expires?349:0;
    const int duty=name=="partial-duty"?500:1000;
    send_frame(frame(1,0,age)+frame(2,duty,age));
    check(!gate.admit_prepared() && state==0 && gate.admit_prepared() && state==duty,"initial order");
    const auto old=deadline();
    check(old==steady_clock::time_point(milliseconds(origin+(age?1:3))),"initial TTL");
    const auto t=gate.begin_compute();
    if (name=="close") {close(writer);writer=-1;}
    else if (name=="close-with-data") {send_frame(frame(3,1000));close(writer);writer=-1;}
    else if (name=="invalid-fd") close(watched);
    else if (name=="fragment") send_frame("NIF1 1000000 3 0 ");
    else if (name=="gap") send_frame(frame(4,1000));
    else if (name=="queue") send_frame(frame(3,0)+frame(4,1000));
    else if (name=="coalesce") send_frame(frame(3,900)+frame(4,0)+frame(5,1000));
    else if (name=="error-read") send_frame(frame(3,1000));
    else if (name=="hold" || name=="service" || name=="partial-duty" || name=="direct"
             || name=="stop" || name=="hit" || inject==interrupted || inject==poll_error)
        send_frame(frame(3,0));
    gate.finish(t);
    const int initial=reads;
    if (name=="hit") tiles=61440;
    gate.confirm_attempt(name=="hit");
    if (name!="hit") {
        check(reads==initial && polls==0 && events.str().find("NDRAIN2 3 ")==std::string::npos
              && state==duty && !tiles,"early miss control");
        tiles=61440;
    }
    check(events.str().find("NRESUME1 2 ")!=std::string::npos,"missing resume");
    armed=true;
    fault=inject;
    const bool lost=name=="close" || name=="close-with-data" || name=="invalid-fd"
                      || name=="fragment" || name=="gap" || name=="error-read";
    const bool timed=inject==expires || inject==forward_wall || inject==backward_wall;
    const bool no_poll=name=="direct" || name=="service" || name=="hit" || name=="stop" || duty<1000;
    if (name=="direct") check(!gate.admit_prepared(),"direct admission");
    else if (name=="service") gate.service_control();
    else if (name=="stop") {
        stop=true;
        check(!gate.wait(stop) && polls==0 && reads==initial,"ignored stop");
        gate.service_control();
    } else if (name!="hit") {
        const bool ok=gate.wait(stop);
        check(ok==(name=="empty" || inject==just_late),"wrong wait outcome");
        if (ok) {
            check(reads==initial && deadline()==old,"cache was reread or extended");
            check(gate.admit_prepared()==(inject!=just_late) && reads>initial,"lost last check");
        }
    }
    const int delta=reads-initial;
    check(polls==int(!no_poll) && delta>0,"unexpected control path");
    if (name=="close" || name=="close-with-data") check(flags&POLLHUP,"expected HUP");
    if (name=="invalid-fd") check(flags&POLLNVAL,"expected POLLNVAL");
    if (name=="queue" || name=="coalesce" || name=="hold") check(flags&POLLIN,"expected POLLIN");
    auto trace=events.str();
    const auto first=trace.find("NPIPE1 CLOSED ");
    check((first!=std::string::npos)==lost,"terminal event");
    if (lost || timed) {
        check(state==-1 && trace.find("NDRAIN2 3 ")==std::string::npos,"invalid grant or ACK");
        fault=none;
        wall=epoch;
        check(!gate.admit_prepared() && state==-1 && events.str()==trace,"grant revived");
        if (timed) {
            send_frame(frame(3,1000));
            check(gate.admit_prepared() && state==1000,"expiry recovery needs fresh grant");
        }
    } else if (name=="empty") check(state==1000 && trace.find("NDRAIN2 3 ")==std::string::npos,"empty");
    else {
        const int seq=name=="coalesce"?4:3;
        const auto ack=trace.find("NDRAIN2 "+std::to_string(seq)+" ");
        check(state==0 && ack!=std::string::npos &&
              trace.find(" 61440 "+std::string(32,'b')+"\n",ack)!=std::string::npos,
              "missing accounted hold");
        if (name=="queue" || name=="coalesce") {
            // All frames fit one read. No more bytes arrive for this resume.
            stop=false;
            check(gate.admit_prepared() && state==1000 && events.str()==trace,"lost in-memory tail");
            gate.finish(gate.begin_compute());
            gate.confirm_attempt();
            check(events.str().find("NRESUME1 "+std::to_string(seq+1)+" ",trace.size())==trace.size(),
                  "queued resume ordering");
        }
    }
    if (name!="invalid-fd") close(watched);
    if (writer>=0) close(writer);
    std::cout<<"ok "<<name<<" poll="<<polls<<" flags="<<flags<<" reads_through_final="<<delta<<std::endl;
}
}
int main() {
    alarm(5);
    for(const char* test:{"empty","hold","queue","coalesce","close","close-with-data","fragment",
                          "invalid-fd","gap","service","direct","partial-duty","stop","hit"}) exercise(test);
    exercise("eintr",interrupted);
    exercise("poll-failure",poll_error);
    exercise("error-read",read_error);
    exercise("cache-deadline-inside-poll",cache_end);
    exercise("monotonic-ttl",expires);
    exercise("wall-ttl",forward_wall);
    exercise("wall-rollback",backward_wall);
    exercise("hold-after-empty-probe",just_late);
}
