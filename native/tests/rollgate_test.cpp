// SPDX-License-Identifier: MIT
#define main miner_engine_reference_main
#include "miner_engine_test.cpp"
#undef main

#include <cerrno>
#include <poll.h>
#include <sys/stat.h>

namespace {
using I = std::int64_t;
using Clock = std::chrono::steady_clock;

I roll_ns() {
    return std::chrono::duration_cast<std::chrono::nanoseconds>(Clock::now().time_since_epoch()).count();
}
void roll_check(bool condition, const char* message) {
    if (!condition) {
        std::cerr << "FAIL " << message << std::endl;
        std::_Exit(2);
    }
}
template<class F> void roll_until(F predicate, const char* message) {
    const auto deadline = Clock::now() + std::chrono::seconds(15);
    while (!predicate() && Clock::now() < deadline)
        std::this_thread::sleep_for(std::chrono::microseconds(100));
    roll_check(predicate(), message);
}

enum class RollMode { continuous, hold, file_error, dir_error, lost_channel };

struct RollTrial {
    RollMode mode;
    int tap[2]{-1, -1};
    int ack[2]{-1, -1};
    std::atomic<bool> stop{false};
    std::atomic<int> calls{0}, forced_calls{0}, admit_calls{0}, permit_calls{0}, force_reads{0};
    // ACK can arrive inside the first permitted(true), before it returns.
    std::atomic<int> first_result{-1};
    int forced_result = -1, reads_with_data = 0;
    bool injected = false;
    std::mutex mu;
    std::condition_variable cv;
    bool entered = false, released = false;
    I file_entry = 0, file_return = 0, dir_entry = 0, dir_return = 0, ack3 = 0;
    int drops = 0, ack_count = 0;
    EngineStats stats;
    ScriptPool pool;
    std::vector<std::uint32_t> indices;
    std::ostringstream events;
    ~RollTrial() {
        for (int fd : tap) if (fd >= 0) ::close(fd);
        for (int fd : ack) if (fd >= 0) ::close(fd);
    }
    std::string frame(int seq, int duty, bool trim = false) const {
        const auto wall = std::chrono::duration_cast<std::chrono::milliseconds>(
            std::chrono::system_clock::now().time_since_epoch()).count();
        return "NIF1 " + std::to_string(wall) + " " + std::to_string(seq) + " " +
               std::to_string(duty) + (trim ? " 1\n" : " 0\n");
    }
    void send(int seq, int duty, bool trim = false) {
        const auto line = frame(seq, duty, trim);
        roll_check(::write(tap[1], line.data(), line.size()) == ssize_t(line.size()), "control write");
    }
    void receive_ack(int seq, std::string& line) {
        pollfd input{ack[0], POLLIN, 0};
        roll_check(::poll(&input, 1, 15000) == 1 && (input.revents & POLLIN), "missing ACK");
        char data[512];
        const auto size = ::read(ack[0], data, sizeof data);
        roll_check(size > 0 && data[size - 1] == '\n', "incomplete ACK");
        line.assign(data, static_cast<std::size_t>(size));
        roll_check(line.find('\n') == line.size() - 1 &&
                   line.rfind("NDRAIN2 " + std::to_string(seq) + " ", 0) == 0, "wrong ACK");
    }
};

struct RollCapture final : std::stringbuf {
    explicit RollCapture(RollTrial* value) : owner(value) {}
    RollTrial* owner;
    int sync() override {
        const auto line = str();
        if (line.rfind("NDRAIN2 3 ", 0) == 0) {
            ++owner->ack_count;
            owner->ack3 = roll_ns();
        }
        owner->events << line;
        if (line.rfind("NDRAIN2 ", 0) == 0)
            roll_check(::write(owner->ack[1], line.data(), line.size()) == ssize_t(line.size()), "ACK pipe");
        str("");
        return 0;
    }
};

RollTrial* roll_test = nullptr;
thread_local bool roll_force_read = false;
thread_local bool roll_armed = false;

void roll_observe_read(int fd, ssize_t size) {
    if (!roll_force_read || !roll_test || fd != roll_test->tap[0]) return;
    ++roll_test->force_reads;
    if (size > 0) ++roll_test->reads_with_data;
}

void roll_reclaim() {
    if (roll_test) ++roll_test->drops;
}

void run_case(const fs::path& root, RollMode mode) {
    if (!fs::exists(root)) fs::create_directories(root);
    roll_check(fs::is_directory(root) && fs::is_empty(root), "non-empty rollgate directory");
    RollTrial t;
    t.mode = mode;
    roll_test = &t;
    roll_check(::pipe(t.tap) == 0 && ::pipe(t.ack) == 0, "rollgate pipes");
    const auto job = notify("rollgate", miss_target());
    const std::string generation(32, 'd');
    Coordinator coordinator;
    MinerLedger ledger(root / "ledger.bin", "rollgate-test");
    RollCapture capture{&t};
    std::ostream output(&capture);
    InferenceGate gate({}, t.stats.inference_duty, roll_reclaim, &output, t.tap[0], &t.stats.tiles, generation);
    auto opt = options();
    opt.gate = &gate;
    opt.defer_a_noise = opt.reserve_group = true;
    opt.max_attempts = mode == RollMode::continuous ? 66 : 65;
    opt.result_queue_cap = 1;
    opt.shape = {1536, 5120};
    opt.proof_worker = true;
    const Compute compute = [&](const neuro::fullk::Input& input) {
        const int number = t.calls++;
        t.indices.push_back(input.signal_attempt);
        roll_check(number < opt.max_attempts, "too many compute calls");
        roll_armed = number == 63;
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
    roll_until([&] { return t.stats.jobs == 1; }, "initial job");
    t.send(2, 1000);
    if (mode != RollMode::continuous) {
        // Queue HOLD only once publication has started. A control check
        // between the previous miss and claim must not consume this frame.
        {
            std::unique_lock<std::mutex> lock(t.mu);
            roll_check(t.cv.wait_for(lock, std::chrono::seconds(15), [&] { return t.entered; }),
                       "rollover fsync entry");
        }
        t.send(3, 0, true);
        if (mode == RollMode::lost_channel) {
            roll_check(::close(t.tap[1]) == 0, "close control channel");
            t.tap[1] = -1;
        }
        {
            std::lock_guard<std::mutex> lock(t.mu);
            t.released = true;
            t.cv.notify_all();
        }
    }
    const bool fail_io = mode == RollMode::file_error || mode == RollMode::dir_error;
    if (mode == RollMode::hold || mode == RollMode::lost_channel) {
        if (mode == RollMode::hold) t.receive_ack(3, line);
        roll_until([&] { return t.first_result.load(std::memory_order_acquire) >= 0; },
                   "no rollover gate decision");
        roll_check(t.first_result == 0 && t.calls == 64 && t.admit_calls == 64 &&
                   t.forced_calls == 1 && t.force_reads == 1 && t.reads_with_data == 1,
                   "early compute/admission or missing HOLD read");
        if (mode == RollMode::hold) {
            std::istringstream frame(line);
            std::string kind, gen, extra;
            I seq, seen, admit, submit, done, ack, tiles;
            roll_check((frame >> kind >> seq >> seen >> admit >> submit >> done >> ack >> tiles >> gen)
                       && !(frame >> extra) && kind == "NDRAIN2" && seq == 3 && gen == generation
                       && tiles == 64 * 61440 && 0 < admit && admit <= submit && submit <= done
                       && done <= t.file_entry && t.dir_return <= seen && seen <= ack && ack <= t.ack3,
                       "early ACK or incorrect rollover snapshot");
            t.send(4, 1000);
        } else {
            roll_check(t.stats.inference_duty == -1, "EOF left the gate open");
        }
    }
    if (fail_io)
        roll_until([&] { return t.stats.fatal.load(); }, "write failure was not fatal");
    else if (mode != RollMode::lost_channel)
        roll_until([&] { return t.calls == opt.max_attempts && t.stats.attempts == opt.max_attempts; },
                   "expected compute count");
    t.stop = true;
    t.pool.wake_receive();
    engine.join();
    roll_test = nullptr;

    roll_check(t.file_entry > 0 && t.injected == fail_io, "missing or unexpected failure");
    if (mode != RollMode::file_error) {
        roll_check(t.file_entry <= t.file_return && t.file_return <= t.dir_entry,
                   "missing file sync or directory entry");
        if (mode != RollMode::dir_error)
            roll_check(t.dir_entry <= t.dir_return, "missing directory sync");
    }
    roll_check(t.ack_count == (mode == RollMode::hold ? 1 : 0), "unexpected rollover ACK count");
    roll_check(t.indices.size() == static_cast<std::size_t>(t.calls), "index trace size");
    for (std::size_t i = 0; i < t.indices.size() && i < 64; ++i)
        roll_check(t.indices[i] == i, "first series index trace");
    if (mode == RollMode::continuous) {
        roll_check(t.calls == 66 && t.stats.misses == 66 && t.stats.cancelled == 0 &&
                   t.indices[64] == 0 && t.indices[65] == 1 &&
                   t.forced_calls == 1 && t.forced_result == 1 && t.force_reads == 1 && t.reads_with_data == 0 &&
                   t.admit_calls == 66 && t.permit_calls >= 66,
                   "continuous GRANT or excess admission");
    } else if (mode == RollMode::hold) {
        roll_check(t.calls == 65 && t.stats.misses == 65 && t.stats.cancelled == 0 &&
                   t.indices[64] == 0 && t.forced_calls == 2 && t.forced_result == 1 &&
                   t.force_reads == 2 && t.reads_with_data == 1 && t.admit_calls == 65 && t.drops == 2,
                   "HOLD cancelled an index or added admission");
    } else {
        roll_check(t.calls == 64 && t.stats.attempts == 64 && t.stats.misses == 64 &&
                   t.admit_calls == 64 && t.events.str().find("NDRAIN2 3 ") == std::string::npos,
                   "failure allowed compute or false ACK");
        if (fail_io)
            roll_check(t.stats.fatal && t.stats.errors == 1 && t.forced_calls == 0 && !ledger.healthy()
                       && !t.dir_return && (mode == RollMode::dir_error || !t.dir_entry),
                       "write error reached refresh or was hidden");
        else
            roll_check(t.forced_calls == 1 && t.forced_result == 0 && !t.stats.fatal,
                       "channel loss did not close admission");
    }
    if (mode == RollMode::continuous || mode == RollMode::hold) {
        roll_check(!t.stats.fatal && !t.stats.errors && !t.stats.unknown && ledger.healthy(),
                   "healthy settlement");
        const auto copy = root / "reopened.bin";
        roll_check(fs::copy_file(root / "ledger.bin", copy), "copy rollgate ledger");
        MinerLedger reopened(copy, "rollgate-test");
        auto parsed = parse_message(job).job;
        parsed.shape = opt.shape;
        parsed.connection = 1;
        const auto plan = reopened.claim(parsed, true, false);
        const auto expected = mode == RollMode::continuous ? 2 : 1;
        roll_check(plan.series == 2 && plan.index == static_cast<std::uint32_t>(expected) &&
                   reopened.healthy() && reopened.report_json().find("\"uncertain\":0") != std::string::npos,
                   "reopened prefix");
    }
    std::cout << "ROLLGATE " << static_cast<int>(mode) << " calls " << t.calls
              << " forced " << t.forced_calls << " reads " << t.force_reads
              << " with_data " << t.reads_with_data << " admit " << t.admit_calls << " cancelled " << t.stats.cancelled << '\n';
}
} // namespace

extern "C" ssize_t __real_read(int, void*, std::size_t);
extern "C" ssize_t __real___read_chk(int, void*, std::size_t, std::size_t);
extern "C" int __real_fsync(int);
extern "C" bool __real__ZN5neuro4host13InferenceGate9permittedEb(void*, bool);
extern "C" bool __real__ZN5neuro4host13InferenceGate14admit_preparedEPl(void*, std::int64_t*);

extern "C" ssize_t __wrap_read(int fd, void* data, std::size_t size) {
    const auto result = __real_read(fd, data, size);
    roll_observe_read(fd, result);
    return result;
}
extern "C" ssize_t __wrap___read_chk(int fd, void* data, std::size_t size, std::size_t capacity) {
    const auto result = __real___read_chk(fd, data, size, capacity);
    roll_observe_read(fd, result);
    return result;
}
extern "C" int __wrap_fsync(int fd) {
    if (!roll_armed || !roll_test || roll_test->stats.attempts != 64) return __real_fsync(fd);
    struct stat info {};
    roll_check(::fstat(fd, &info) == 0, "identify fsync descriptor");
    const bool directory = S_ISDIR(info.st_mode);
    const auto fail_sync = [] {
        roll_test->injected = true;
        errno = EIO;
        return -1;
    };
    if (!directory && !roll_test->file_entry) {
        roll_test->file_entry = roll_ns();
        if (roll_test->mode != RollMode::continuous) {
            {
                std::lock_guard<std::mutex> lock(roll_test->mu);
                roll_test->entered = true;
                roll_test->cv.notify_all();
            }
            {
                std::unique_lock<std::mutex> lock(roll_test->mu);
                roll_check(roll_test->cv.wait_for(lock, std::chrono::seconds(15),
                                                  [&] { return roll_test->released; }), "release fsync");
            }
        }
        if (roll_test->mode == RollMode::file_error) return fail_sync();
        const int result = __real_fsync(fd);
        roll_test->file_return = roll_ns();
        return result;
    }
    if (directory && !roll_test->dir_entry) {
        roll_test->dir_entry = roll_ns();
        if (roll_test->mode == RollMode::dir_error) return fail_sync();
    }
    const int result = __real_fsync(fd);
    if (directory && !roll_test->dir_return) roll_test->dir_return = roll_ns();
    return result;
}
extern "C" bool __wrap__ZN5neuro4host13InferenceGate9permittedEb(void* gate, bool force) {
    if (roll_test) {
        ++roll_test->permit_calls;
        if (force) {
            roll_check(roll_test->dir_return > 0 && roll_test->calls == 64,
                       "forced refresh outside published rollover");
            ++roll_test->forced_calls;
            roll_force_read = true;
        }
    }
    const bool result = __real__ZN5neuro4host13InferenceGate9permittedEb(gate, force);
    if (roll_test && force) {
        roll_force_read = false;
        roll_test->forced_result = result ? 1 : 0;
        if (roll_test->forced_calls == 1)
            roll_test->first_result.store(roll_test->forced_result, std::memory_order_release);
    }
    return result;
}
extern "C" bool __wrap__ZN5neuro4host13InferenceGate14admit_preparedEPl(void* gate, std::int64_t* read_ns) {
    const bool result = __real__ZN5neuro4host13InferenceGate14admit_preparedEPl(gate, read_ns);
    if (roll_test) ++roll_test->admit_calls;
    return result;
}

int main(int argc, char** argv) {
    alarm(60);
    roll_check(argc == 2, "usage: neuro_rollgate_test BUILD_DIR");
    roll_check(::setenv("RAYON_NUM_THREADS", "2", 1) == 0, "Rayon configuration");
    const auto root = fs::path(argv[1]) / ("rollgate-" + std::to_string(roll_ns()));
    for (auto mode : {RollMode::continuous, RollMode::hold, RollMode::file_error,
                      RollMode::dir_error, RollMode::lost_channel}) {
        run_case(root / std::to_string(static_cast<int>(mode)), mode);
    }
    return 0;
}
