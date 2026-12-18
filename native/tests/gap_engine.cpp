// SPDX-License-Identifier: MIT
// GAPENGINE1. Only the arithmetic result is synthetic. Test journals only.
#include "fixture.hpp"
#include <algorithm>
#include <array>
#include <cstdlib>
#include <ext/stdio_filebuf.h>
#include <iomanip>
#include <poll.h>
#include <unistd.h>
#include "blake3.h"

namespace {
using I=std::int64_t;
using Clock=std::chrono::steady_clock;
using namespace std::chrono;
using Prof=AttemptProfile;
constexpr unsigned warm=5, counted=10, cycles=warm+counted;
constexpr I tile_count=61440;
constexpr char scope[]="GAPENGINE1-local-synthetic";
constexpr char jobid[]="controlled";
static_assert(Clock::is_steady && cycles<64);

I ns(Clock::time_point time=Clock::now()) {
    return duration_cast<nanoseconds>(time.time_since_epoch()).count();
}
void ensure(bool ok,const char* why) {
    if (!ok) {
        std::cerr<<"FAIL "<<why<<std::endl;
        std::_Exit(2);
    }
}
struct Pipe {
    int fd[2];
    Pipe() {ensure(pipe(fd)==0,"pipe");}
    ~Pipe() {close(fd[0]); close(fd[1]);}
    void send(const char* data,std::size_t n) const {
        ensure(n>0 && n<512 && write(fd[1],data,n)==ssize_t(n),"pipe write");
    }
    void readable() const {
        pollfd p{fd[0],POLLIN,0};
        ensure(poll(&p,1,2000)==1 && p.revents==POLLIN,"pipe timeout or closure");
    }
};
struct Lines {
    const Pipe& p;
    std::string buffered;
    std::string next() {
        for (;;) {
            auto pos=buffered.find('\n');
            if (pos!=std::string::npos) {
                std::string line=buffered.substr(0,pos);
                buffered.erase(0,pos+1);
                return line;
            }
            p.readable();
            char buf[512];
            auto n=read(p.fd[0],buf,sizeof buf);
            ensure(n>0 && buffered.size()+n<2048,"invalid event stream");
            buffered.append(buf,n);
        }
    }
    void complete() {
        pollfd f{p.fd[0],POLLIN,0};
        ensure(buffered.empty() && poll(&f,1,0)==0,"trailing event");
    }
};
struct Publication {
    I before{},after{};
    std::string frame,event;
    void put(const Pipe& p,unsigned seq) {
        const auto now=duration_cast<milliseconds>(system_clock::now().time_since_epoch()).count();
        frame="NIF1 "+std::to_string(now)+" "+std::to_string(seq)
             +(seq==1?" 0 1\n":(seq%2?" 0 0\n":" 1000 0\n"));
        before=ns();
        p.send(frame.data(),frame.size());
        after=ns();
    }
    I receive(Lines& lines,unsigned seq,const std::string& gen) {
        event=lines.next();
        std::istringstream row(event);
        std::string tag,tail;
        unsigned n=0;
        ensure(bool(row>>tag>>n) && n==seq,"sequence");
        if (seq%2) {
            I seen,a,s,d,ack,tiles;
            std::string generation;
            ensure(tag=="NDRAIN2" && bool(row>>seen>>a>>s>>d>>ack>>tiles>>generation)
                 && !(row>>tail) && generation==gen && tiles==(seq/2)*tile_count
                 && before<=seen && seen<=ack,"HOLD snapshot");
            return ack;
        }
        I d,a,prev;
        ensure(tag=="NRESUME1" && bool(row>>d>>a>>prev) && !(row>>tail)
               && before<=a && a<=d,"completion event");
        return d;
    }
};
std::string fingerprint(const neuro::fullk::Input& x) {
    // All vectors passed to this callback, including the compact mutation prefix.
    blake3_hasher h;
    blake3_hasher_init(&h);
    auto field=[&](const auto& a) {blake3_hasher_update(&h,&a,sizeof a);};
    auto values=[&](const auto& a) {
        field(a.size());
        if (!a.empty()) blake3_hasher_update(&h,a.data(),a.size()*sizeof(a[0]));
    };
    field(x.shape.rows); field(x.shape.cols); field(x.device_fuse_a); field(x.device_jackpot);
    field(x.bt_resident_stamp); field(x.signal_stamp); field(x.signal_attempt); field(x.changed_row);
    values(x.a); values(x.bt); values(x.signal_a); values(x.signal_rows);
    values(x.a_noise_seed); values(x.a_noise_label); values(x.jackpot_bound);
    std::array<unsigned char,32> bytes{};
    blake3_hasher_finalize(&h,bytes.data(),bytes.size());
    std::ostringstream s;
    for (auto c:bytes) s<<std::hex<<std::setw(2)<<std::setfill('0')<<unsigned(c);
    return s.str();
}

struct Sample {
    unsigned phase=0,index=0,rows=0;
    I started{},granted{},reserved{},ready{},submitted{},read_ns{},entry{},miss{},deadline{};
    I barrier_start{},barrier_end{},return_mark{},done{},completed{},verified{},finished{};
    std::string digest,active,held;
    void completion(const Prof& p) {
        done=ns(p.pending.done);
        completed=ns(p.stamps[Prof::completed]);
        verified=ns(p.stamps[Prof::verified]);
        finished=ns(p.stamps[Prof::finished]);
    }
    void print(unsigned i) const {
        std::cout<<"panel "<<i<<' '<<phase<<' '<<index<<' '<<rows<<' '<<digest<<'\n'
          <<"marks "<<started<<' '<<granted<<' '<<reserved<<' '<<ready<<' '<<submitted<<' '
          <<read_ns<<' '<<entry<<' '<<miss<<' '<<deadline<<' '<<barrier_start<<' '<<barrier_end
          <<' '<<return_mark<<' '<<done<<' '<<completed<<' '<<verified<<' '<<finished<<'\n'
          <<"active "<<active<<'\n'<<"held "<<held<<'\n';
    }
};
void run(const fs::path& path,int pair,const std::string& gen) {
    const auto notification=notify(jobid,miss_target());
    const auto during=fs::path(path.string()+".during");
    const auto clean=fs::path(path.string()+".clean");
    ensure(fs::is_regular_file(path) && !fs::exists(during) && !fs::exists(clean),"fresh copy required");
    ScriptPool pool;
    pool.push(notification);
    Coordinator coordinator;
    MinerLedger ledger(path,scope);
    EngineStats stats;
    auto opt=options();
    opt.shape={1536,5120};
    opt.defer_a_noise=opt.reserve_group=true;
    opt.max_attempts=cycles+1; // leave a turn to process the last HOLD
    ensure(!opt.scan_batch && neuro::fullk::tile_count(opt.shape)==tile_count,"geometry");
    Pipe permits,events,callback;
    __gnu_cxx::stdio_filebuf<char> buf(dup(events.fd[1]),std::ios::out);
    std::ostream out(&buf);
    Lines lines{events,{}};
    Prof profile;
    InferenceGate gate({},stats.inference_duty,nullptr,&out,permits.fd[0],&stats.tiles,gen);
    opt.gate=&gate;
    opt.timing=&profile;
    std::atomic<bool> stop{false};
    std::array<Publication,2*cycles+1> writes{};
    std::array<Sample,cycles> samples{};
    std::array<unsigned,5> phases{200,800,1400,2000,2600};
    for (unsigned i=0;i<cycles;++i) samples[i].phase=phases[(3*(i%5)+i/5+pair)%phases.size()];
    unsigned calls=0;
    Compute one=[&](const neuro::fullk::Input& x) {
        const I entry=ns();
        const auto i=calls++;
        ensure(i<cycles && profile.attempts==i && stats.attempts==i && stats.misses==i
            && stats.tiles==i*tile_count && stats.inference_duty==1000,"one callback per grant");
        auto& m=samples[i];
        m.entry=entry;
        auto result=miss_result(x); // synthetic. No arithmetic, CUDA, proof or submission.
        m.miss=ns();
        const unsigned char signal=static_cast<unsigned char>(i);
        callback.send(reinterpret_cast<const char*>(&signal),1);
        // Same compute thread. No cross-thread inspection of a live profile.
        if (i) samples[i-1].completion(profile);
        m.started=ns(profile.stamps[Prof::start]);
        m.granted=ns(profile.stamps[Prof::granted]);
        m.reserved=ns(profile.stamps[Prof::reserved]);
        m.ready=ns(profile.stamps[Prof::ready]);
        m.submitted=ns(profile.stamps[Prof::submitted]);
        m.read_ns=profile.read_ns;
        m.deadline=ns(gate.control_deadline(Clock::now()+seconds(1)));
        m.index=x.signal_attempt;
        m.rows=x.signal_rows.size();
        ensure(neuro::fullk::compact_panel(x.shape) && x.device_fuse_a && x.device_jackpot
             && m.index==i && m.rows==i+1 && x.signal_a.size()==4096 && x.signal_rows.back()==x.changed_row,
             "wrong compact panel");
        m.digest=fingerprint(x);
        m.active=ledger.report_json();
        ensure(report_field(m.active,jobid,"next")==int(i+1),"incorrect in-flight ledger prefix");
        if (!i) fs::copy_file(path,during); // crash snapshot during warmup only
        // Model a long enough callback, as in controlled_compact. Never wait for ACK here.
        // Only the real gate consumes the bytes. No change to its poll or admission rules.
        m.barrier_start=ns();
        permits.readable();
        m.barrier_end=ns();
        std::this_thread::sleep_until(Clock::time_point(nanoseconds(entry))+3200us);
        m.return_mark=ns();
        ensure(m.return_mark>=m.deadline,"synthetic callback shorter than cached grant");
        return result;
    };
    // The test controller is the only NIF1 writer. All inputs are synthetic.
    writes[0].put(permits,1);
    std::thread worker([&] {run_miner(coordinator,ledger,pool,one,opt,stop,stats);});
    I ack=writes[0].receive(lines,1,gen);
    const auto limit=Clock::now()+seconds(2);
    while ((stats.jobs!=1 || stats.inference_duty!=0) && !stats.fatal && Clock::now()<limit)
        std::this_thread::sleep_for(1ms);
    ensure(stats.jobs==1 && stats.inference_duty==0 && !stats.attempts && !stats.fatal,"start paused");
    for (unsigned i=0;i<cycles;++i) {
        auto& m=samples[i];
        const auto seq=2*i+2;
        auto& grant=writes[seq-1];
        auto& revoke=writes[seq];
        std::this_thread::sleep_until(Clock::time_point(nanoseconds(ack))+microseconds(m.phase));
        grant.put(permits,seq);
        callback.readable();
        unsigned char observed=255;
        ensure(read(callback.fd[0],&observed,1)==1 && observed==i,"callback order");
        revoke.put(permits,seq+1);
        grant.receive(lines,seq,gen);
        ack=revoke.receive(lines,seq+1,gen);
        ensure(!stats.fatal && !stats.errors && !stats.cancelled && stats.jobs==1 && stats.attempts==i+1
             && stats.misses==i+1 && stats.tiles==(i+1)*tile_count,"counts after HOLD");
        m.held=ledger.report_json();
        ensure(report_field(m.held,jobid,"next")==int(i+1),"incorrect prefix after HOLD");
    }
    stop.store(true);
    pool.wake_receive();
    worker.join();
    lines.complete();
    ensure(calls==cycles && profile.attempts==cycles && !profile.overflow && profile.hits.empty()
        && stats.attempts==cycles && stats.misses==cycles && stats.tiles==cycles*tile_count
        && !stats.fatal && !stats.errors && !stats.cancelled && !stats.found && !stats.stale
        && !stats.accepted && !stats.rejected && !stats.unknown && !stats.submits && !stats.duplicates
        && !stats.unmatched_responses && stats.jobs==1 && stats.connections==1
        && stats.inference_duty==0 && pool.count_method("mining.submit")==0
        && pool.count_method("mining.authorize")==1 && ledger.healthy(),"engine final counters");
    samples.back().completion(profile);
    fs::copy_file(path,clean);
    auto job=parse_message(notification).job;
    job.shape=opt.shape;
    // Probe only disposable copies. The original clean ledger remains untouched.
    auto resume_path=fs::path(path.string()+".resume");
    auto crash_path=fs::path(path.string()+".crash");
    fs::copy_file(clean,resume_path);
    fs::copy_file(during,crash_path);
    const auto resume=MinerLedger(resume_path,scope).claim(job);
    const auto crash=MinerLedger(crash_path,scope).claim(job);
    ensure(resume.series==1 && resume.index==cycles && crash.series==2 && !crash.index,
           "checkpoint replay");
    std::cout<<"group "<<pair<<' '<<gen<<' '<<warm<<' '<<counted<<'\n';
    for (unsigned i=0;i<writes.size();++i) {
        auto& w=writes[i];
        std::cout<<"write "<<w.before<<' '<<w.after<<' '<<w.frame<<w.event<<'\n';
        if (i && !(i%2)) samples[i/2-1].print(i/2-1);
    }
    std::cout<<"final "<<ledger.report_json()<<'\n'
             <<"counters "<<calls<<' '<<profile.attempts<<' '<<stats.attempts<<' '<<stats.misses
             <<' '<<stats.tiles<<' '<<stats.inference_duty<<' '<<stats.cancelled<<' '<<stats.fatal
             <<' '<<stats.errors<<' '<<stats.found<<' '<<stats.submits<<' '<<stats.accepted
             <<' '<<stats.unknown<<' '<<stats.jobs<<' '<<stats.connections<<'\n'
             <<"reopen "<<resume.series<<' '<<resume.index<<' '<<crash.series<<' '<<crash.index<<'\n';
}
}
int main(int argc,char** argv) {
    alarm(9);
    ensure(argc==3 || argc==5,"arguments");
    if (argc==3 && std::string(argv[1])=="init") {
        ensure(!fs::exists(argv[2]),"template exists");
        MinerLedger seed(argv[2],scope);
        ensure(seed.healthy() && seed.connection()==0,"template");
        std::cout<<seed.report_json()<<'\n';
    } else {
        ensure(argc==5 && std::string(argv[1])=="run","run args");
        run(argv[2],std::stoi(argv[3]),argv[4]);
    }
    return std::cout?0:1;
}
