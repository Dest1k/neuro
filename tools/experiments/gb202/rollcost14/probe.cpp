// SPDX-License-Identifier: MIT
// Paired CPU measurement of permitted(bool) with rollover refresh on or off.
#include "fixture.hpp"

#include <condition_variable>
#include <poll.h>
#include <sys/stat.h>
#include <unistd.h>

namespace {
using Clock = std::chrono::steady_clock;
using I = std::int64_t;
constexpr char scope[] = "ROLLCOST14-closed";
thread_local bool armed = false;
thread_local bool in_poll = false;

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
    const auto deadline = Clock::now() + std::chrono::seconds(15);
    while (!predicate() && Clock::now() < deadline)
        std::this_thread::sleep_for(std::chrono::microseconds(100));
    check(predicate(), message);
}

struct Trial {
    std::string scenario, variant, generation = "0123456789abcdef0123456789abcdef";
    int tap[2]{-1, -1}, ack[2]{-1, -1};
    std::atomic<bool> stop{false};
    std::atomic<int> calls{0}, admit_calls{0}, requested_calls{0}, forced_calls{0};
    std::atomic<int> poll_reads{0}, poll_read_data{0};
    int permit_result = -1, drops = 0, calls_at_ack = -1, resume_index = -1;
    bool refresh = false;
    std::mutex mu;
    std::condition_variable cv;
    bool entered = false, released = false;
    I compute64_end = 0, compute65 = 0;
    I file_entry = 0, file_return = 0, dir_entry = 0, dir_return = 0;
    I poll_begin = 0, poll_end = 0;
    I hold_start = 0, read3 = 0, drop3 = 0, ack3 = 0, received3 = 0, grant4 = 0, read4 = 0;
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
        if (seq == 3) hold_start = begin;
        if (seq == 4) grant4 = begin;
    }
    I receive_ack(int seq, std::string& line) {
        pollfd input{ack[0], POLLIN, 0};
        check(::poll(&input, 1, 15000) == 1 && (input.revents & POLLIN), "missing ACK");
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
        if (line.rfind("NDRAIN2 3 ", 0) == 0) owner->ack3 = at;
        if (line.rfind("NDRAIN2 ", 0) == 0)
            check(::write(owner->ack[1], line.data(), line.size()) == ssize_t(line.size()), "ACK forwarding");
        str("");
        return 0;
    }
};

Trial* test = nullptr;

void observe_read(int fd, const void* bytes, ssize_t size) {
    if (!test) return;
    if (in_poll && fd == test->tap[0]) {
        ++test->poll_reads;
        if (size > 0) ++test->poll_read_data;
    }
    if (fd != test->tap[0] || size <= 0) return;
    const std::string_view text(static_cast<const char*>(bytes), static_cast<std::size_t>(size));
    if (text.find(" 3 0 ") != std::string::npos && !test->read3) test->read3 = stamp();
    if (text.find(" 4 1000 ") != std::string::npos && !test->read4) test->read4 = stamp();
}

void reclaim() {
    if (!test) return;
    ++test->drops;
    if (test->drops == 2) test->drop3 = stamp();
}

void export_result(const fs::path& root, const Trial& t, std::uint64_t series, std::uint32_t next) {
    std::ofstream out(root / "result.json");
    check(static_cast<bool>(out), "result JSON");
    out << "{\"schema\":\"neuro.rollcost14.result.v1\",\"scenario\":\"" << t.scenario
        << "\",\"variant\":\"" << t.variant << '"';
    const auto field = [&](const char* name, I value) { out << ",\"" << name << "\":" << value; };
    for (const auto& [name, value] : std::vector<std::pair<const char*, I>>{
        {"compute64_end", t.compute64_end}, {"compute65", t.compute65},
        {"file_entry", t.file_entry}, {"file_return", t.file_return},
        {"dir_entry", t.dir_entry}, {"dir_return", t.dir_return},
        {"poll_begin", t.poll_begin}, {"poll_end", t.poll_end},
        {"poll_reads", t.poll_reads.load()}, {"poll_read_data", t.poll_read_data.load()},
        {"requested_calls", t.requested_calls.load()}, {"forced_calls", t.forced_calls.load()},
        {"permit_result", t.permit_result}, {"admit_calls", t.admit_calls.load()},
        {"hold_start", t.hold_start}, {"read3", t.read3}, {"drop3", t.drop3}, {"ack3", t.ack3},
        {"received3", t.received3}, {"grant4", t.grant4}, {"read4", t.read4},
        {"calls", t.calls.load()}, {"calls_at_ack", t.calls_at_ack},
        {"attempts", t.stats.attempts.load()}, {"cancelled", t.stats.cancelled.load()},
        {"drops", t.drops}, {"resume_index", t.resume_index},
        {"series", static_cast<I>(series)}, {"next_index", next}}) field(name, value);
    out << "}\n";
    std::ofstream events(root / "events.log");
    events << t.events.str();
    check(static_cast<bool>(events), "event export");
}

void exercise(const fs::path& root, const std::string& scenario, const std::string& variant) {
    if (!fs::exists(root)) fs::create_directories(root);
    check(fs::is_directory(root) && fs::is_empty(root), "experiment directory is not empty");
    Trial t;
    t.scenario = scenario;
    t.variant = variant;
    t.refresh = variant == "refresh";
    test = &t;
    check(::pipe(t.tap) == 0 && ::pipe(t.ack) == 0, "fixture pipes");
    const auto job = notify("rollcost", miss_target());
    Coordinator coordinator;
    MinerLedger ledger(root / "ledger.bin", scope);
    Capture capture{&t};
    std::ostream output(&capture);
    InferenceGate gate({}, t.stats.inference_duty, reclaim, &output, t.tap[0], &t.stats.tiles, t.generation);
    auto opt = options();
    opt.gate = &gate;
    opt.defer_a_noise = opt.reserve_group = true;
    opt.max_attempts = scenario == "continuous" ? 66 : 65;
    opt.result_queue_cap = 1;
    opt.shape = {1536, 5120};
    opt.proof_worker = true;
    const Compute compute = [&](const neuro::fullk::Input& input) {
        const int number = t.calls++;
        t.indices.push_back(input.signal_attempt);
        check(number < opt.max_attempts, "too many compute calls");
        if (number == 63) {
            armed = true;
            t.compute64_end = stamp();
        } else if (number == 64) {
            armed = false;
            t.resume_index = static_cast<int>(input.signal_attempt);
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
    t.pool.push(job);
    until([&] { return t.stats.jobs == 1; }, "initial job");
    t.send(2, 1000, false);
    if (scenario == "hold") {
        {
            std::unique_lock<std::mutex> lock(t.mu);
            check(t.cv.wait_for(lock, std::chrono::seconds(15), [&] { return t.entered; }),
                  "rollover fsync entry");
        }
        t.send(3, 0, true);
        {
            std::lock_guard<std::mutex> lock(t.mu);
            t.released = true;
            t.cv.notify_all();
        }
        t.received3 = t.receive_ack(3, line);
        t.calls_at_ack = t.calls.load();
        // Do not wait for permitted() to return before resuming.
        t.send(4, 1000, false);
    }
    until([&] { return t.calls == opt.max_attempts && t.stats.attempts == opt.max_attempts; },
          "expected compute count");
    t.stop = true;
    t.pool.wake_receive();
    engine.join();
    test = nullptr;

    check(t.indices.size() == static_cast<std::size_t>(t.calls), "index trace size");
    for (std::size_t i = 0; i < 64; ++i) check(t.indices[i] == i, "first series index");
    check(t.poll_begin && t.poll_end >= t.poll_begin && t.file_entry && t.file_return >= t.file_entry &&
          t.dir_entry && t.dir_return >= t.dir_entry && t.requested_calls >= 1,
          "missing rollover observations");
    check(!t.stats.fatal && !t.stats.errors && !t.stats.unknown && ledger.healthy(), "healthy settlement");
    if (scenario == "continuous") {
        check(t.calls == 66 && t.stats.misses == 66 && t.stats.cancelled == 0 &&
              t.indices[64] == 0 && t.indices[65] == 1 && t.admit_calls == 66 &&
              t.requested_calls == 1 && t.permit_result == 1,
              "continuous GRANT");
    } else {
        const int lost = t.permit_result;
        check(t.calls == 65 && t.stats.misses == 65 && t.calls_at_ack == 64 && t.drops == 2 &&
              (lost == 0 || lost == 1) && t.stats.cancelled == lost && t.resume_index == lost &&
              t.indices[64] == static_cast<std::uint32_t>(lost) && t.admit_calls == 65 + lost &&
              t.hold_start <= t.read3 && t.read3 <= t.drop3 && t.drop3 <= t.ack3 &&
              t.dir_return <= t.ack3 && t.ack3 <= t.received3 && t.received3 <= t.grant4 &&
              t.grant4 <= t.read4 && t.read4 <= t.compute65,
              "HOLD/ACK/resume ordering");
        check(t.events.str().find(" 3932160 ") != std::string::npos &&
              t.events.str().find("NRESUME1 4 ") != std::string::npos,
              "HOLD snapshot or resume marker");
    }
    if (variant == "refresh") {
        const int expected = scenario == "continuous" ? 1 : 2;
        check(t.forced_calls == expected, "forced refresh count");
        if (scenario == "hold") check(t.permit_result == 0 && t.stats.cancelled == 0, "refresh lost index zero");
    } else {
        check(t.forced_calls == 0, "cached variant used forced refresh");
    }
    const auto copy = root / "reopened.bin";
    check(fs::copy_file(root / "ledger.bin", copy), "copy ledger");
    MinerLedger reopened(copy, scope);
    auto parsed = parse_message(job).job;
    parsed.shape = opt.shape;
    parsed.connection = 1;
    const auto plan = reopened.claim(parsed, true, false);
    const auto expected = scenario == "continuous" ? 2 : 1 + t.stats.cancelled.load();
    check(plan.series == 2 && plan.index == static_cast<std::uint32_t>(expected) && reopened.healthy() &&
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
    if (!test || !armed || test->stats.attempts != 64) return __real_fsync(fd);
    struct stat info {};
    check(::fstat(fd, &info) == 0, "identify fsync descriptor");
    const bool directory = S_ISDIR(info.st_mode);
    if (!directory && !test->file_entry) {
        test->file_entry = stamp();
        if (test->scenario == "hold") {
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
extern "C" bool __wrap__ZN5neuro4host13InferenceGate9permittedEb(void* gate, bool force) {
    if (test && force) {
        ++test->requested_calls;
        if (!test->poll_begin) test->poll_begin = stamp();
        in_poll = true;
    }
    const bool effective = force && test && test->refresh;
    const bool result = __real__ZN5neuro4host13InferenceGate9permittedEb(gate, effective);
    if (test && force) {
        in_poll = false;
        if (effective) ++test->forced_calls;
        if (!test->poll_end) {
            test->poll_end = stamp();
            test->permit_result = result ? 1 : 0;
        }
    }
    return result;
}
extern "C" bool __wrap__ZN5neuro4host13InferenceGate14admit_preparedEPl(void* gate, std::int64_t* read_ns) {
    const bool result = __real__ZN5neuro4host13InferenceGate14admit_preparedEPl(gate, read_ns);
    if (test) ++test->admit_calls;
    return result;
}

int main(int argc, char** argv) {
    alarm(40);
    check(argc == 4, "usage: rollcost14_probe continuous|hold refresh|cached DIR");
    const std::string scenario = argv[1], variant = argv[2];
    check((scenario == "continuous" || scenario == "hold") &&
          (variant == "refresh" || variant == "cached"), "unknown scenario or variant");
    check(::setenv("RAYON_NUM_THREADS", "2", 1) == 0, "Rayon configuration");
    exercise(argv[3], scenario, variant);
    return 0;
}
