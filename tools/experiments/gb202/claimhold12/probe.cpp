// SPDX-License-Identifier: MIT
// Linux CPU-only HOLD experiment at the first grouped claim of a new series.
#include "fixture.hpp"

#include <condition_variable>
#include <poll.h>
#include <sys/stat.h>
#include <atomic>
#include <unistd.h>

namespace {
using Clock = std::chrono::steady_clock;
using I = std::int64_t;
constexpr char scope[] = "CLAIMHOLD12-closed";

I stamp() {
    return std::chrono::duration_cast<std::chrono::nanoseconds>(Clock::now().time_since_epoch()).count();
}
void check(bool condition, const char* message) {
    if (!condition) {
        std::cerr << "FAIL " << message << std::endl;
        std::_Exit(2);
    }
}
template<class F> void until(F predicate, const char* message) {
    const auto deadline = Clock::now() + std::chrono::seconds(10);
    while (!predicate() && Clock::now() < deadline)
        std::this_thread::sleep_for(std::chrono::microseconds(100));
    check(predicate(), message);
}

// Only the issuer that ran compute 64 may identify rollover I/O.
thread_local bool armed = false;

struct Trial {
    std::string mode;
    std::string generation = "0123456789abcdef0123456789abcdef";
    int tap[2]{-1, -1};
    int ack[2]{-1, -1};
    std::atomic<bool> stop{false};
    std::atomic<int> calls{0};
    std::atomic<bool> decision_ready{false};
    InferenceGate* gate = nullptr;
    EngineStats stats;
    ScriptPool pool;
    std::mutex mu;
    std::condition_variable cv;
    bool entered = false, released = false;
    I file_entry = 0, file_call = 0, file_return = 0, dir_entry = 0, dir_return = 0;
    I ack_write_begin = 0, ack_write_end = 0;
    I hold_start = 0, hold_end = 0, grant4 = 0;
    I read3 = 0, read4 = 0, drop3 = 0, ack3 = 0, received3 = 0, permit3 = 0, compute65 = 0;
    int permit_result = -1, prototype_result = -1, drops = 0, calls_at_ack = -1, resume_index = -1;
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
    I send(int seq, int duty, bool trim) {
        const auto line = frame(seq, duty, trim);
        const auto begin = stamp();
        check(::write(tap[1], line.data(), line.size()) == ssize_t(line.size()), "command write");
        const auto end = stamp();
        if (seq == 3) { hold_start = begin; hold_end = end; }
        if (seq == 4) grant4 = begin;
        return begin;
    }
    void release_barrier() {
        std::lock_guard<std::mutex> lock(mu);
        released = true;
        cv.notify_all();
    }
    I receive_ack(int seq, std::string& line) {
        pollfd input{ack[0], POLLIN, 0};
        check(::poll(&input, 1, 10000) == 1 && (input.revents & POLLIN), "missing ACK");
        char data[512];
        const auto size = ::read(ack[0], data, sizeof data);
        const auto received = stamp();
        check(size > 0 && data[size - 1] == '\n', "incomplete ACK");
        line.assign(data, static_cast<std::size_t>(size));
        check(line.find('\n') == line.size() - 1 &&
              line.rfind("NDRAIN2 " + std::to_string(seq) + " ", 0) == 0, "wrong ACK");
        return received;
    }
};

struct Capture final : std::stringbuf {
    explicit Capture(Trial* value) : owner(value) {}
    Trial* owner;
    int sync() override {
        const auto line = str();
        const auto at = stamp();
        owner->events << line;
        const bool third = line.rfind("NDRAIN2 3 ", 0) == 0;
        if (third) owner->ack3 = at;
        if (line.rfind("NDRAIN2 ", 0) == 0) {
            check(line.size() <= 512 && line.back() == '\n', "invalid ACK frame");
            if (third) owner->ack_write_begin = stamp();
            const auto sent = ::write(owner->ack[1], line.data(), line.size());
            if (third) owner->ack_write_end = stamp();
            check(sent == ssize_t(line.size()), "ACK forwarding");
        }
        str("");
        return 0;
    }
};

Trial* test = nullptr;

void observe_read(int fd, const void* bytes, ssize_t size) {
    if (!test || fd != test->tap[0] || size <= 0) return;
    const std::string_view text(static_cast<const char*>(bytes), static_cast<std::size_t>(size));
    if (text.find(" 3 0 ") != std::string::npos && !test->read3) test->read3 = stamp();
    if (text.find(" 4 1000 ") != std::string::npos && !test->read4) test->read4 = stamp();
}

void reclaim() {
    if (!test) return;
    ++test->drops;
    if (test->drops == 2) test->drop3 = stamp();
}

void export_result(const fs::path& root, const Trial& t, std::uint64_t series, std::uint32_t index) {
    std::ofstream out(root / "result.json");
    check(static_cast<bool>(out), "result JSON");
    const auto field = [&](const char* name, I value) { out << ",\"" << name << "\":" << value; };
    out << "{\"schema\":\"neuro.claimhold12.result.v2\",\"mode\":\"" << t.mode << '"';
    field("file_entry", t.file_entry);
    field("file_call", t.file_call);
    field("file_return", t.file_return);
    field("ack_write_begin", t.ack_write_begin);
    field("ack_write_end", t.ack_write_end);
    field("dir_entry", t.dir_entry);
    field("dir_return", t.dir_return);
    field("hold_start", t.hold_start);
    field("hold_end", t.hold_end);
    field("read3", t.read3);
    field("drop3", t.drop3);
    field("ack3", t.ack3);
    field("received3", t.received3);
    field("permit3", t.permit3);
    field("grant4", t.grant4);
    field("read4", t.read4);
    field("compute65", t.compute65);
    field("calls", t.calls.load());
    field("calls_at_ack", t.calls_at_ack);
    field("attempts", t.stats.attempts.load());
    field("cancelled", t.stats.cancelled.load());
    field("drops", t.drops);
    field("permit_result", t.permit_result);
    field("prototype_result", t.prototype_result);
    field("resume_index", t.resume_index);
    field("series", static_cast<I>(series));
    field("next_index", index);
    out << "}\n";
    std::ofstream events(root / "events.log");
    events << t.events.str();
    check(static_cast<bool>(events), "event export");
}

void exercise(const fs::path& root, const std::string& mode) {
    if (!fs::exists(root)) fs::create_directories(root);
    check(fs::is_directory(root) && fs::is_empty(root), "experiment directory is not empty");
    Trial t;
    t.mode = mode;
    test = &t;
    check(::pipe(t.tap) == 0 && ::pipe(t.ack) == 0, "fixture pipes");
    const auto job = notify("claimhold", miss_target());
    Coordinator coordinator;
    MinerLedger ledger(root / "ledger.bin", scope);
    Capture capture{&t};
    std::ostream output(&capture);
    InferenceGate gate({}, t.stats.inference_duty, reclaim, &output, t.tap[0], &t.stats.tiles, t.generation);
    t.gate = &gate;
    auto opt = options();
    opt.gate = &gate;
    opt.defer_a_noise = opt.reserve_group = true;
    opt.max_attempts = 65;
    opt.result_queue_cap = 1;
    opt.shape = {1536, 5120};
    opt.proof_worker = true;
    const Compute compute = [&](const neuro::fullk::Input& input) {
        const int number = t.calls++;
        const int expected = number < 64 ? number : (t.permit_result == 0 ? 0 : 1);
        check(number < 65 && input.signal_attempt == static_cast<unsigned>(expected), "compute index");
        if (number == 63) armed = true;
        if (number == 64) {
            armed = false;
            t.resume_index = expected;
            t.compute65 = stamp();
        }
        neuro::fullk::Result result;
        result.jackpot_evaluated = true;
        result.jackpot_hit = false;
        return result;
    };
    t.send(1, 0, true);
    std::thread engine([&] { run_miner(coordinator, ledger, t.pool, compute, opt, t.stop, t.stats); });
    std::string line;
    t.receive_ack(1, line);
    until([&] { return t.stats.inference_duty == 0; }, "initial trim");
    t.pool.push(job);
    until([&] { return t.stats.jobs == 1; }, "initial job");
    t.send(2, 1000, false);
    {
        std::unique_lock<std::mutex> lock(t.mu);
        check(t.cv.wait_for(lock, std::chrono::seconds(10), [&] { return t.entered; }),
              "rollover fsync entry");
    }
    t.send(3, 0, true);
    if (mode != "observed") t.release_barrier();
    t.received3 = t.receive_ack(3, line);
    t.calls_at_ack = t.calls.load();
    until([&] { return t.decision_ready.load(std::memory_order_acquire); }, "post-claim gate decision");
    check(t.calls_at_ack == 64 && t.stats.attempts == 64 && t.stats.misses == 64,
          "HOLD did not stop the rollover compute");
    t.send(4, 1000, false);
    until([&] { return t.calls == 65 && t.stats.attempts == 65 && t.stats.misses == 65; },
          "resume after HOLD");
    t.stop = true;
    t.pool.wake_receive();
    engine.join();
    test = nullptr;
    check(t.read3 && t.drop3 && t.ack3 && t.permit3 &&
          (t.permit_result == 0 || t.permit_result == 1),
          "HOLD was not processed before admission");
    check(t.drops == 2 && t.read4 && t.compute65 >= t.read4 && t.compute65 >= t.grant4,
          "resume ordering or reclaim");
    const int expected_cancelled = t.permit_result == 1 ? 1 : 0;
    check(t.stats.cancelled == expected_cancelled && t.resume_index == expected_cancelled &&
          !t.stats.found && !t.stats.submits && !t.stats.accepted &&
          !t.stats.fatal && !t.stats.errors && !t.stats.unknown && !t.stats.rejected &&
          t.stats.tiles == 65ull * neuro::fullk::tile_count(opt.shape) && ledger.healthy(),
          "engine settlement");
    check(t.events.str().find("NRESUME1 4 ") != std::string::npos, "missing resume marker");
    const auto copy = root / "reopened.bin";
    check(fs::copy_file(root / "ledger.bin", copy), "copy ledger");
    MinerLedger reopened(copy, scope);
    auto parsed = parse_message(job).job;
    parsed.shape = opt.shape;
    parsed.connection = 1;
    const auto plan = reopened.claim(parsed, true, false);
    check(plan.series == 2 && plan.index == static_cast<std::uint32_t>(1 + expected_cancelled) &&
          reopened.healthy() && reopened.report_json().find("\"uncertain\":0") != std::string::npos,
          "exact series/index after clean restart");
    check(t.file_entry && t.file_entry <= t.file_call && t.file_call <= t.file_return &&
          t.file_return <= t.dir_entry && t.dir_entry <= t.dir_return &&
          t.file_entry <= t.hold_start && t.hold_start <= t.dir_return && t.dir_return <= t.read3,
          "HOLD not linked to publication or serviced before durability");
    check(t.hold_start <= t.read3 && t.read3 <= t.drop3 && t.drop3 <= t.ack3 &&
          t.ack3 <= t.ack_write_begin && t.ack_write_begin <= t.ack_write_end &&
          t.ack_write_begin <= t.received3 && t.received3 <= t.grant4,
          "HOLD/reclaim/ACK ordering");
    if (mode != "observed") check(t.hold_end <= t.file_call, "HOLD not queued at barrier");
    if (mode == "postclaim") check(t.prototype_result == 0 && t.permit_result == 0,
                                    "post-claim check missed queued HOLD");
    export_result(root, t, plan.series, plan.index);
}
} // namespace

extern "C" ssize_t __real_read(int, void*, std::size_t);
extern "C" ssize_t __real___read_chk(int, void*, std::size_t, std::size_t);
extern "C" int __real_fsync(int);
extern "C" bool __real__ZN5neuro4host13InferenceGate9permittedEv(void*);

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
extern "C" int __wrap_fsync(int fd) {
    if (!armed || !test || test->stats.attempts != 64) return __real_fsync(fd);
    struct stat info {};
    const bool directory = ::fstat(fd, &info) == 0 && S_ISDIR(info.st_mode);
    if (!directory && !test->file_entry) {
        test->file_entry = stamp();
        {
            std::lock_guard<std::mutex> lock(test->mu);
            test->entered = true;
            test->cv.notify_all();
        }
        if (test->mode != "observed") {
            std::unique_lock<std::mutex> lock(test->mu);
            check(test->cv.wait_for(lock, std::chrono::seconds(10), [&] { return test->released; }),
                  "release fsync barrier");
        }
        test->file_call = stamp();
        const int result = __real_fsync(fd);
        test->file_return = stamp();
        return result;
    }
    if (directory && !test->dir_entry) test->dir_entry = stamp();
    const int result = __real_fsync(fd);
    if (directory && !test->dir_return) test->dir_return = stamp();
    return result;
}
extern "C" bool __wrap__ZN5neuro4host13InferenceGate9permittedEv(void* gate) {
    if (!armed || !test || !test->file_entry || test->permit3)
        return __real__ZN5neuro4host13InferenceGate9permittedEv(gate);
    check(test->dir_return && gate == test->gate, "unexpected permit before publication");
    // A queued HOLD is guaranteed by the barrier. Reuse the gate's uncached
    // read only for that negative case. Never grant a launch from this hook.
    const bool fresh = test->mode == "postclaim";
    const bool result = fresh ? test->gate->admit_prepared()
                              : __real__ZN5neuro4host13InferenceGate9permittedEv(gate);
    if (fresh) {
        check(!result && test->read3 && test->ack3, "missing queued HOLD");
        test->prototype_result = 0;
    }
    test->permit_result = result ? 1 : 0;
    test->permit3 = stamp();
    test->decision_ready.store(true, std::memory_order_release);
    return result;
}

int main(int argc, char** argv) {
    alarm(30);
    check(argc == 3, "usage: claimhold12_probe observed|barrier|postclaim DIR");
    const std::string mode = argv[1];
    check(mode == "observed" || mode == "barrier" || mode == "postclaim", "unknown mode");
    check(::setenv("RAYON_NUM_THREADS", "2", 1) == 0, "Rayon configuration");
    exercise(argv[2], mode);
    return 0;
}
