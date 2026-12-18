// SPDX-License-Identifier: MIT
// One Linux CPU owner. All N* lines come from the stock gate and progress sampler.
#include "neuro/inference_gate.hpp"
#include <sys/ioctl.h>
#include <unistd.h>
#include <chrono>
#include <iostream>
#include <sstream>
#include <stdexcept>
#include <thread>
#include <array>
#include <vector>
#include <cstdint>
using namespace std::chrono;
using namespace neuro::host;
using Clock = steady_clock;
using I = std::int64_t;
static_assert(Clock::is_steady);
static I ns() { return duration_cast<nanoseconds>(Clock::now().time_since_epoch()).count(); }
static I wall() { return duration_cast<milliseconds>(system_clock::now().time_since_epoch()).count(); }
static void check(bool ok, const char* text) { if (!ok) throw std::runtime_error(text); }
struct Pipe {
    int fd[2];
    Pipe() { check(::pipe(fd)==0,"pipe"); }
    ~Pipe() { ::close(fd[0]); ::close(fd[1]); }
    void put(const std::string& bytes) {
        check(::write(fd[1],bytes.data(),bytes.size())==ssize_t(bytes.size()),"pipe write");
    }
    int queued() const {
        int n=-1;
        check(::ioctl(fd[1],FIONREAD,&n)==0,"FIONREAD");
        return n;
    }
};
struct Sink : std::stringbuf {
    Pipe wire;
    bool slow_output=false;
    int count=0;
    std::ostringstream raw, meta;
    int sync() override {
        const auto enter=ns();
        auto bytes=str();
        str("");
        if (slow_output && bytes.rfind("NDRAIN2 4 ",0)==0)
            std::this_thread::sleep_for(milliseconds(405)); // deliberately slow transport
        const auto wall_before=wall(), start=ns();
        wire.put(bytes);
        const auto end=ns(), wall_after=wall();
        char buffer[512];
        const auto got=::read(wire.fd[0],buffer,sizeof buffer);
        const auto received=ns();
        check(got>0 && std::string(buffer,got)==bytes && wire.queued()==0,"event wire changed");
        raw.write(buffer,got);
        meta<<"out "<<count++<<' '<<enter<<' '<<start<<' '<<end<<' '<<received<<' '
            <<wall_before<<' '<<wall_after<<' '<<got<<'\n';
        return 0;
    }
};
struct Trial {
    std::string mode, generation;
    Pipe controls;
    Sink sink;
    std::ostream events{&sink};
    std::ostringstream meta;
    std::atomic<int> state{-2};
    std::atomic<std::uint64_t> tiles{0};
    unsigned reclaimed=0, callbacks=0;
    int seq=0, bytes5=0;
    Clock::time_point fifth_sent{};
    static thread_local Trial* active;
    void send(int n,int duty,int trim) {
        check(++seq==n,"command sequence");
        const auto start=ns(), ms=wall();
        const auto line="NIF1 "+std::to_string(ms)+" "+std::to_string(n)+" "+
            std::to_string(duty)+" "+std::to_string(trim)+"\n";
        const auto before=ns();
        controls.put(line);
        const auto after=ns();
        if (n==5) { fifth_sent=Clock::now(); bytes5=int(line.size()); }
        meta<<"cmd "<<start<<' '<<before<<' '<<after<<' '<<ns()<<' '<<line;
    }
    static void release() {
        auto& self=*active;
        const auto enter=ns(), wall_enter=wall();
        const auto n=++self.reclaimed;
        if (n==2 && self.mode=="reclaim") {
            std::this_thread::sleep_for(milliseconds(405)); // only #4, no actual memory operation
            self.send(5,0,1); // writer only, no recursive gate call
            std::this_thread::sleep_for(milliseconds(3));
        }
        self.meta<<"reclaim "<<n<<' '<<enter<<' '<<ns()<<' '<<wall_enter<<' '<<wall()<<'\n';
    }
    void sample() {
        check(write_progress_sample(events,tiles,state),"progress");
    }
    void probe(InferenceGate& gate,const char* tag) {
        const auto start=ns();
        const auto allow=gate.admit_prepared();
        const auto end=ns();
        meta<<"probe "<<tag<<' '<<start<<' '<<end<<' '<<allow<<' '<<state.load()
            <<' '<<reclaimed<<' '<<callbacks<<' '<<tiles.load()<<' '<<controls.queued()<<'\n';
        check(!allow,"launch on HOLD");
    }
    void compute(InferenceGate& gate) {
        check(gate.admit_prepared() && state==1000,"missing grant");
        const auto begin=gate.begin_compute();
        // CPU counting fixture only, no proof or mining. Visit every 8x16 cell
        // of a 1536x5120 logical panel. Report only completed full grids.
        volatile std::uint64_t visits=0;
        for (int row=0; row<1536; row+=8)
            for (int col=0; col<5120; col+=16) ++visits;
        const auto done=gate.finish(begin);
        check(visits==61440,"incomplete synthetic grid");
        ++callbacks;
        tiles.fetch_add(visits);
        gate.confirm_attempt(false);
        meta<<"work "<<callbacks<<' '<<duration_cast<nanoseconds>(begin.time_since_epoch()).count()
            <<' '<<duration_cast<nanoseconds>(done.time_since_epoch()).count()<<' '<<visits<<'\n';
        sample();
    }
    void run() {
        active=this;
        sink.slow_output=mode=="sink";
        InferenceGate gate({},state,&release,&events,controls.fd[0],&tiles,generation);
        send(1,0,1); // startup trim outside the audited phases
        probe(gate,"startup");
        check(state==0 && reclaimed==1,"startup trim");
        sample();
        send(2,0,0);
        probe(gate,"cold");
        sample(); sample();
        meta<<"phase cold "<<ns()<<'\n';
        send(3,1000,0);
        compute(gate); compute(gate);
        meta<<"phase warmup "<<ns()<<'\n';
        send(4,0,1);
        probe(gate,"trim");
        check(reclaimed==2 && callbacks==2 && tiles==122880,"release or work mismatch");
        if (mode=="reclaim") check(controls.queued()==bytes5 && bytes5>0,"successor consumed");
        sample(); sample();
        if (seq==4) send(5,0,1);
        check(controls.queued()==bytes5,"lost fresh HOLD");
        std::this_thread::sleep_until(fifth_sent+milliseconds(110));
        probe(gate,"fresh");
        check(state==0 && reclaimed==2 && !controls.queued(),"fresh HOLD failed");
        sample(); sample();
        std::this_thread::sleep_until(fifth_sent+milliseconds(190));
        probe(gate,"reread");
        check(state==0 && reclaimed==2,"early expiration or double reclaim");
        sample();
        meta<<"phase warm_hold "<<ns()<<'\n';
        // Deliberate gap outside the measured phases. A new 350 ms TTL from
        // either the first read or the repeat would still be alive here.
        std::this_thread::sleep_until(fifth_sent+milliseconds(380));
        probe(gate,"expired");
        check(state==-1 && reclaimed==2 && callbacks==2 && tiles==122880,"TTL or total");
        sample();
        active=nullptr;
        std::cout<<sink.raw.str();
        std::cerr<<"case "<<mode<<' '<<generation<<'\n'<<meta.str()<<sink.meta.str();
    }
};
thread_local Trial* Trial::active=nullptr;
int main(int argc,char** argv) try {
    check(argc==3,"expected case and generation");
    Trial t;
    t.mode=argv[1];t.generation=argv[2];
    check(t.mode=="normal" || t.mode=="reclaim" || t.mode=="sink","unknown scenario");
    t.run();
    return std::cout && std::cerr ? 0 : 1;
} catch(const std::exception& e) {
    std::cerr<<"ERROR "<<e.what()<<'\n';
    return 1;
}
