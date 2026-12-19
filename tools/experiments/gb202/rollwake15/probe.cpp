// SPDX-License-Identifier: MIT
// CPU-only repeated-HOLD experiment for the existing NEURO_PIPE_WAKE option.
#include "fixture.hpp"
#include <condition_variable>
#include <poll.h>
#include <sys/resource.h>
#include <sys/stat.h>
#include <unistd.h>

#ifdef STAGEHOLD28
namespace neuro::host {
extern bool predict_next;
extern unsigned matches, fallbacks;
#ifdef STAGEDEFER30
extern unsigned forecast_count;
extern std::int64_t second_created;
#endif
}
#endif

namespace {
using Clock = std::chrono::steady_clock;
using I = std::int64_t;
constexpr char scope[] = "ROLLWAKE15-closed";
thread_local bool armed = false;

I stamp() {
    return std::chrono::duration_cast<std::chrono::nanoseconds>(Clock::now().time_since_epoch()).count();
}
I cpu_ns() {
    rusage usage{};
    if (::getrusage(RUSAGE_SELF, &usage) != 0) return -1;
    return (usage.ru_utime.tv_sec + usage.ru_stime.tv_sec) * 1000000000LL +
           (usage.ru_utime.tv_usec + usage.ru_stime.tv_usec) * 1000LL;
}
void check(bool condition, const char* message) {
    if (!condition) {
        std::cerr << "FAIL " << message << std::endl;
        std::_Exit(2);
    }
}
template<class F> void until(F predicate, const char* message) {
    const auto deadline = Clock::now() + std::chrono::seconds(15);
    while (!predicate() && Clock::now() < deadline)
        std::this_thread::sleep_for(std::chrono::microseconds(100));
    check(predicate(), message);
}

struct Trial {
    std::string mode, generation = "0123456789abcdef0123456789abcdef";
    int tap[2]{-1, -1}, ack[2]{-1, -1};
    std::atomic<bool> stop{false};
    std::atomic<int> calls{0}, forced_calls{0}, admit_calls{0};
    int permit_result = -1, cancelled = 0, drops = 0;
    std::mutex mu;
    std::condition_variable cv;
    bool entered = false, released = false;
#ifdef STAGEHOLD28
    I claim_entry = 0, claim_start = 0, claim_return = 0;
#else
    I file_entry = 0, file_return = 0;
#endif
    I dir_entry = 0, dir_return = 0;
    I hold3 = 0, ack3 = 0, received3 = 0, grant4 = 0, read4 = 0, compute65 = 0;
    I hold5 = 0, ack5 = 0, received5 = 0, grant6 = 0, read6 = 0, compute66 = 0;
#ifdef STAGEDEFER30
    I before_hold_cpu = -1;
#endif
    I quiet_cpu[4]{-1, -1, -1, -1};
    EngineStats stats;
    ScriptPool pool;
    std::vector<std::uint32_t> indices;
    std::ostringstream events;
    ~Trial() {
        for (int fd : tap) if (fd >= 0) ::close(fd);
        for (int fd : ack) if (fd >= 0) ::close(fd);
    }
    std::string frame(int seq, int duty, bool trim) const {
        const auto wall = std::chrono::duration_cast<std::chrono::milliseconds>(
            std::chrono::system_clock::now().time_since_epoch()).count();
        return "NIF1 " + std::to_string(wall) + " " + std::to_string(seq) + " " +
               std::to_string(duty) + (trim ? " 1\n" : " 0\n");
    }
    void send(int seq, int duty, bool trim) {
        const auto line = frame(seq, duty, trim);
        const auto begin = stamp();
        check(::write(tap[1], line.data(), line.size()) == ssize_t(line.size()), "control write");
        if (seq == 3) hold3 = begin;
        if (seq == 4) grant4 = begin;
        if (seq == 5) hold5 = begin;
        if (seq == 6) grant6 = begin;
    }
    I receive_ack(int seq, std::string& line) {
        pollfd input{ack[0], POLLIN, 0};
        const int ready = ::poll(&input, 1, 15000);
        if (ready != 1 || !(input.revents & POLLIN)) std::cerr << "ACK timeout seq " << seq << '\n';
        check(ready == 1 && (input.revents & POLLIN), "missing ACK");
        char data[512];
        const auto size = ::read(ack[0], data, sizeof data);
        const auto received = stamp();
        check(size > 0 && data[size - 1] == '\n', "incomplete ACK");
        line.assign(data, static_cast<std::size_t>(size));
        check(line.find('\n') == line.size() - 1 &&
              line.rfind("NDRAIN2 " + std::to_string(seq) + " ", 0) == 0, "wrong ACK");
        return received;
    }
    void quiet() {
        std::this_thread::sleep_for(std::chrono::milliseconds(25));
    }
};

struct Capture final : std::stringbuf {
    explicit Capture(Trial* value) : owner(value) {}
    Trial* owner;
    int sync() override {
        const auto line = str();
        const auto at = stamp();
        owner->events << line;
        if (line.rfind("NDRAIN2 3 ", 0) == 0) owner->ack3 = at;
        if (line.rfind("NDRAIN2 5 ", 0) == 0) owner->ack5 = at;
        if (line.rfind("NDRAIN2 ", 0) == 0)
            check(::write(owner->ack[1], line.data(), line.size()) == ssize_t(line.size()), "ACK pipe");
        str("");
        return 0;
    }
};

Trial* test = nullptr;

void observe_read(int fd, const void* bytes, ssize_t size) {
    if (!test || fd != test->tap[0] || size <= 0) return;
    const std::string_view text(static_cast<const char*>(bytes), static_cast<std::size_t>(size));
    if (text.find(" 4 1000 ") != std::string::npos && !test->read4) test->read4 = stamp();
    if (text.find(" 6 1000 ") != std::string::npos && !test->read6) test->read6 = stamp();
}
void reclaim() {
    if (test) ++test->drops;
}

void export_result(const fs::path& root, const Trial& t, std::uint64_t series, std::uint32_t next) {
    std::ofstream out(root / "result.json");
    check(static_cast<bool>(out), "result JSON");
#ifdef STAGEDEFER30
    out << "{\"schema\":\"neuro.stagedefer30.result.v1\",\"mode\":\"" << t.mode << '"';
#elif defined(STAGEHOLD28)
    out << "{\"schema\":\"neuro.stagehold28.result.v1\",\"mode\":\"" << t.mode << '"';
#else
    out << "{\"schema\":\"neuro.rollwake15.result.v1\",\"mode\":\"" << t.mode << '"';
#endif
    const auto field = [&](const char* name, I value) { out << ",\"" << name << "\":" << value; };
    for (const auto& [name, value] : std::vector<std::pair<const char*, I>>{
#ifdef STAGEHOLD28
        {"claim_entry", t.claim_entry}, {"claim_start", t.claim_start}, {"claim_return", t.claim_return},
        {"staged", STAGEHOLD28}, {"matches", neuro::host::matches}, {"fallbacks", neuro::host::fallbacks},
#else
        {"file_entry", t.file_entry}, {"file_return", t.file_return},
#endif
#ifdef STAGEDEFER30
        {"deferred", STAGEDEFER30}, {"before_hold_cpu", t.before_hold_cpu},
        {"forecasts", neuro::host::forecast_count}, {"second_created", neuro::host::second_created},
#endif
        {"dir_entry", t.dir_entry}, {"dir_return", t.dir_return},
        {"hold3", t.hold3}, {"ack3", t.ack3}, {"received3", t.received3},
        {"grant4", t.grant4}, {"read4", t.read4}, {"compute65", t.compute65},
        {"hold5", t.hold5}, {"ack5", t.ack5}, {"received5", t.received5},
        {"grant6", t.grant6}, {"read6", t.read6}, {"compute66", t.compute66},
        {"quiet_cpu_0", t.quiet_cpu[0]}, {"quiet_cpu_1", t.quiet_cpu[1]},
        {"quiet_cpu_2", t.quiet_cpu[2]}, {"quiet_cpu_3", t.quiet_cpu[3]},
        {"calls", t.calls.load()}, {"attempts", t.stats.attempts.load()},
        {"cancelled", t.stats.cancelled.load()}, {"drops", t.drops},
        {"forced_calls", t.forced_calls.load()}, {"permit_result", t.permit_result},
        {"admit_calls", t.admit_calls.load()}, {"inference_duty", t.stats.inference_duty.load()},
        {"series", static_cast<I>(series)}, {"next_index", next}}) field(name, value);
    out << "}\n";
    std::ofstream events(root / "events.log");
    events << t.events.str();
    check(static_cast<bool>(events), "event export");
}

void exercise(const fs::path& root, const std::string& mode, const fs::path& initial = {}) {
    if (!fs::exists(root)) fs::create_directories(root);
    check(fs::is_directory(root) && fs::is_empty(root), "experiment directory is not empty");
    if (!initial.empty()) fs::copy_file(initial, root / "ledger.bin");
    Trial t;
    t.mode = mode;
    test = &t;
    check(::pipe(t.tap) == 0 && ::pipe(t.ack) == 0, "fixture pipes");
    const auto job = notify("rollwake", miss_target());
    Coordinator coordinator;
    MinerLedger ledger(root / "ledger.bin", scope);
    Capture capture{&t};
    std::ostream output(&capture);
    InferenceGate gate({}, t.stats.inference_duty, reclaim, &output, t.tap[0], &t.stats.tiles, t.generation);
    auto opt = options();
    opt.gate = &gate;
    opt.defer_a_noise = opt.reserve_group = true;
    opt.max_attempts = mode == "hold" ? 66 : 65;
    opt.result_queue_cap = 1;
    opt.shape = {1536, 5120};
    opt.proof_worker = true;
    const Compute compute = [&](const neuro::fullk::Input& input) {
        const int number = t.calls++;
        t.indices.push_back(input.signal_attempt);
        check(number < opt.max_attempts, "too many compute calls");
        armed = number == 63;
        if (number == 64) t.compute65 = stamp();
        if (number == 65) t.compute66 = stamp();
        neuro::fullk::Result result;
        result.jackpot_evaluated = true;
        result.jackpot_hit = false;
        return result;
    };
    t.send(1, 0, true);
    std::thread engine([&] { run_miner(coordinator, ledger, t.pool, compute, opt, t.stop, t.stats); });
    std::string line;
    t.receive_ack(1, line);
    t.pool.push(job);
    until([&] { return t.stats.jobs == 1; }, "initial job");
    t.send(2, 1000, false);
    {
        std::unique_lock<std::mutex> lock(t.mu);
        check(t.cv.wait_for(lock, std::chrono::seconds(15), [&] { return t.entered; }), "publication barrier");
    }
#ifdef STAGEDEFER30
    t.before_hold_cpu = cpu_ns();
#endif
    t.send(3, 0, true);
    {
        std::lock_guard<std::mutex> lock(t.mu);
        t.released = true;
        t.cv.notify_all();
    }
    t.received3 = t.receive_ack(3, line);
    check(t.calls == 64, "compute during first HOLD");
    t.quiet_cpu[0] = cpu_ns();
    t.quiet();
    t.quiet_cpu[1] = cpu_ns();
    if (mode == "lost") {
        check(::close(t.tap[1]) == 0, "close control pipe");
        t.tap[1] = -1;
        until([&] { return t.stats.inference_duty == -1; }, "channel loss did not close grant");
    } else {
        t.send(4, 1000, false);
        until([&] { return t.calls == 65 && t.stats.misses == 65; }, "first resume");
        t.received5 = t.receive_ack(5, line);
        check(t.calls == 65, "compute during second HOLD");
        t.quiet_cpu[2] = cpu_ns();
        t.quiet();
        t.quiet_cpu[3] = cpu_ns();
        t.send(6, 1000, false);
    }
    if (mode == "hold")
        until([&] { return t.calls == 66 && t.stats.attempts == 66; }, "second resume");
    t.stop = true;
    t.pool.wake_receive();
    engine.join();
    test = nullptr;

    check(t.indices.size() == static_cast<std::size_t>(t.calls), "index trace size");
    for (std::size_t i = 0; i < t.indices.size() && i < 64; ++i) check(t.indices[i] == i, "first series index");
#ifdef STAGEHOLD28
    neuro::host::predict_next = false;
    unsigned expected_fallbacks = STAGEHOLD28;
#ifdef STAGEDEFER30
    const auto created = neuro::host::second_created;
    if (STAGEDEFER30 && mode == "lost") {
        expected_fallbacks = 0;
        check(!created, "forecast after lost grant");
    } else if (STAGEDEFER30) {
        check(t.compute65 <= created && created <= t.hold5, "forecast outside first resumed miss");
    } else {
        check(t.claim_start <= created && created <= t.claim_return, "forecast outside claim");
    }
    check(neuro::host::forecast_count == 1 + expected_fallbacks, "unexpected forecast count");
    check(t.before_hold_cpu >= 0 && t.before_hold_cpu <= t.quiet_cpu[0], "invalid process CPU");
#endif
    check(neuro::host::matches == STAGEHOLD28 && neuro::host::fallbacks == expected_fallbacks,
          "wrong number of forecasts or superseded checkpoints");
    check(t.claim_entry && t.claim_entry <= t.hold3 && t.hold3 <= t.claim_start &&
          t.claim_start <= t.dir_entry && t.dir_entry <= t.dir_return &&
          t.dir_return <= t.claim_return && t.claim_return <= t.ack3,
          "inconsistent claim or publication timestamps");
#else
    check(t.file_entry && t.file_return >= t.file_entry && t.dir_return >= t.dir_entry,
          "missing publication timestamps");
#endif
    if (mode == "hold") {
        const int cancelled = t.stats.cancelled.load();
        check(t.calls == 66 && t.stats.misses == 66 && (cancelled == 0 || cancelled == 1) &&
              t.indices[64] == 0 && t.indices[65] == static_cast<std::uint32_t>(1 + cancelled) &&
              t.forced_calls == 2 && t.permit_result == 0 &&
              t.admit_calls == 66 + cancelled && t.drops == 3,
              "repeated HOLD indices or admissions");
        check(t.dir_return <= t.ack3 && t.ack3 <= t.received3 && t.received3 <= t.grant4 &&
              t.grant4 <= t.read4 && t.read4 <= t.compute65 && t.compute65 <= t.hold5 &&
              t.hold5 <= t.ack5 && t.ack5 <= t.received5 && t.received5 <= t.grant6 &&
              t.grant6 <= t.read6 && t.read6 <= t.compute66,
              "repeated HOLD ordering");
        check(t.events.str().find("NRESUME1 4 ") != std::string::npos &&
              t.events.str().find("NRESUME1 6 ") != std::string::npos,
              "missing resume events");
    } else {
        check(t.calls == 64 && t.stats.attempts == 64 && t.stats.inference_duty == -1 &&
              t.events.str().find("NDRAIN2 4 ") == std::string::npos &&
              t.events.str().find("NPIPE1 CLOSED ") != std::string::npos,
              "false grant or ACK after channel loss");
    }
    check(!t.stats.fatal && !t.stats.errors && ledger.healthy(), "settlement health");
    const auto copy = root / "reopened.bin";
    check(fs::copy_file(root / "ledger.bin", copy), "copy ledger");
    MinerLedger reopened(copy, scope);
    auto parsed = parse_message(job).job;
    parsed.shape = opt.shape;
    parsed.connection = 1;
    const auto plan = reopened.claim(parsed, true, false);
    const auto expected = mode == "hold" ? 2 + t.stats.cancelled.load() : 0;
    check(plan.series == 2 && plan.index == static_cast<std::uint32_t>(expected) &&
          reopened.report_json().find("\"uncertain\":0") != std::string::npos,
          "reopened prefix");
    export_result(root, t, plan.series, plan.index);
}
} // namespace

extern "C" ssize_t __real_read(int, void*, std::size_t);
extern "C" ssize_t __real___read_chk(int, void*, std::size_t, std::size_t);
extern "C" int __real_fsync(int);
extern "C" bool __real__ZN5neuro4host13InferenceGate9permittedEb(void*, bool);
extern "C" bool __real__ZN5neuro4host13InferenceGate14admit_preparedEPl(void*, std::int64_t*);
extern "C" bool __real__ZN5neuro4host13InferenceGate4waitERKSt6atomicIbE(void*, const std::atomic<bool>*);

extern "C" ssize_t __wrap_read(int fd, void* data, std::size_t size) {
    const auto result = __real_read(fd, data, size);
    const int error = errno;
    observe_read(fd, data, result);
    errno = error;
    return result;
}
extern "C" ssize_t __wrap___read_chk(int fd, void* data, std::size_t size, std::size_t capacity) {
    const auto result = __real___read_chk(fd, data, size, capacity);
    const int error = errno;
    observe_read(fd, data, result);
    errno = error;
    return result;
}
#ifdef STAGEHOLD28
#include "claim.inc"
#else
extern "C" int __wrap_fsync(int fd) {
    if (!test || !armed || test->stats.attempts != 64) return __real_fsync(fd);
    struct stat info {};
    check(::fstat(fd, &info) == 0, "identify fsync descriptor");
    const bool directory = S_ISDIR(info.st_mode);
    if (!directory && !test->file_entry) {
        test->file_entry = stamp();
        {
            std::lock_guard<std::mutex> lock(test->mu);
            test->entered = true;
            test->cv.notify_all();
        }
        {
            std::unique_lock<std::mutex> lock(test->mu);
            check(test->cv.wait_for(lock, std::chrono::seconds(15), [&] { return test->released; }),
                  "release fsync");
        }
        const int result = __real_fsync(fd);
        test->file_return = stamp();
        return result;
    }
    if (directory && !test->dir_entry) test->dir_entry = stamp();
    const int result = __real_fsync(fd);
    if (directory && !test->dir_return) test->dir_return = stamp();
    return result;
}
#endif
extern "C" bool __wrap__ZN5neuro4host13InferenceGate9permittedEb(void* gate, bool force) {
    const bool result = __real__ZN5neuro4host13InferenceGate9permittedEb(gate, force);
    if (test && force) {
        ++test->forced_calls;
        if (test->forced_calls == 1) test->permit_result = result ? 1 : 0;
    }
    return result;
}
extern "C" bool __wrap__ZN5neuro4host13InferenceGate14admit_preparedEPl(void* gate, std::int64_t* read_ns) {
    const bool result = __real__ZN5neuro4host13InferenceGate14admit_preparedEPl(gate, read_ns);
    if (test) ++test->admit_calls;
    return result;
}
extern "C" bool __wrap__ZN5neuro4host13InferenceGate4waitERKSt6atomicIbE(
    void* gate, const std::atomic<bool>* stop) {
    if (test && test->mode == "hold" && test->calls == 65 && !test->hold5) test->send(5, 0, true);
    return __real__ZN5neuro4host13InferenceGate4waitERKSt6atomicIbE(gate, stop);
}

int main(int argc, char** argv) {
    alarm(40);
#ifdef STAGEHOLD28
    if (argc == 3 && std::string(argv[1]) == "init") {
        check(!fs::exists(argv[2]), "initial ledger exists");
        MinerLedger initial(argv[2], scope);
        return 0;
    }
    check(argc == 4, "usage: stagehold28 hold|lost DIR INITIAL");
    neuro::host::predict_next = STAGEHOLD28;
#else
    check(argc == 3, "usage: rollwake15_probe hold|lost DIR");
#endif
    const std::string mode = argv[1];
    check(mode == "hold" || mode == "lost", "unknown mode");
    check(::setenv("RAYON_NUM_THREADS", "2", 1) == 0, "Rayon configuration");
#ifdef STAGEHOLD28
    exercise(argv[2], mode, argv[3]);
#else
    exercise(argv[2], mode);
#endif
    return 0;
}
