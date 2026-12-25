// SPDX-License-Identifier: MIT
// CPU only. Link the engine, gate and mining_job with NEURO_DECODE_ONCE=1.
#define main unused_engine_suite359
#include "../../../../native/tests/miner_engine_test.cpp"
#undef main

#if !defined(NEURO_DECODE_ONCE) || NEURO_DECODE_ONCE != 1
#error "requires the isolated one-shot engine"
#endif

namespace {
using namespace std::chrono;
const std::string generation359(32, 'b');

std::int64_t tick() {
    return duration_cast<nanoseconds>(steady_clock::now().time_since_epoch()).count();
}

struct Control359 {
    int fd[2];
    Control359() { require(::pipe(fd) == 0, "private control pipe"); }
    ~Control359() { ::close(fd[0]); ::close(fd[1]); }
    std::int64_t send(int seq, int duty, bool trim = false) {
        const auto ms = duration_cast<milliseconds>(system_clock::now().time_since_epoch()).count();
        const auto line = "NIF1 " + std::to_string(ms) + " " + std::to_string(seq)
                        + " " + std::to_string(duty) + (trim ? " 1\n" : " 0\n");
        const auto before = tick();
        require(::write(fd[1], line.data(), line.size()) == ssize_t(line.size()), "NIF1 write");
        return before;
    }
};

// Only the issuer accesses the stream buffer. The controller reads a copy
// after flush, so a partially written line can never trigger a grant.
struct Records359 : std::stringbuf {
    std::mutex mu;
    std::condition_variable cv;
    std::deque<std::string> lines;
    int sync() override {
        std::lock_guard<std::mutex> lock(mu);
        lines.push_back(str());
        str("");
        cv.notify_one();
        return 0;
    }
    template<class... Fields>
    void read(const std::string& tag, int seq, Fields&... fields) {
        std::unique_lock<std::mutex> lock(mu);
        require(cv.wait_for(lock, seconds(2), [&] { return !lines.empty(); }),
                "missing " + tag + " " + std::to_string(seq));
        const auto line = lines.front();
        lines.pop_front();
        std::istringstream input(line);
        std::string actual, extra;
        int number;
        require(!line.empty() && line.back() == '\n' && (input >> actual >> number)
                && actual == tag && number == seq && (input >> ... >> fields)
                && !(input >> extra), "unexpected event: " + line);
    }
};

struct Drain359 {
    std::int64_t seen, admit, submit, done, ack;
    Drain359(Records359& records, int seq, std::int64_t sent, std::uint64_t expected) {
        std::uint64_t tiles;
        std::string generation;
        records.read("NDRAIN2", seq, seen, admit, submit, done, ack, tiles, generation);
        require(tiles == expected && generation == generation359, "drain counter or generation");
        require(sent <= seen && seen <= ack && ack <= tick(), "drain ordering");
        if (!expected) require(!admit && !submit && !done, "work before permission");
    }
};

void exercise359(bool cancel) {
    TemporaryDirectory dir;
    ScriptPool pool;
    pool.push(notify("once359", miss_target()));
    Coordinator coordinator;
    MinerLedger ledger(dir.root / "once.ledger", "once359");
    EngineStats stats;
    Control359 control;
    Records359 records;
    std::ostream events(&records);
    InferenceGate gate({}, stats.inference_duty, nullptr, &events, control.fd[0],
                       &stats.tiles, generation359);
    auto opt = options();
    opt.gate = &gate;
    opt.max_attempts = 0;
    opt.defer_a_noise = true;
    const auto tiles = neuro::fullk::tile_count(opt.shape);
    std::atomic<bool> stop{false};
    std::atomic<int> calls{0};
    std::atomic<std::int64_t> entered{0};
    Compute compute = [&](const neuro::fullk::Input& input) {
        entered = tick();
        ++calls;
        return miss_result(input);
    };
    const auto initial = control.send(1, 0, true);
    std::exception_ptr failure;
    std::thread worker([&] {
        try { run_miner(coordinator, ledger, pool, compute, opt, stop, stats); }
        catch (...) { failure = std::current_exception(); }
    });
    StopJoin join{stop, worker};
    Drain359 trim(records, 1, initial, 0);
    require(wait_until([&] { return stats.jobs == 1; }, 1000), "scripted job not delivered");
    require(!calls && !stats.attempts && !stats.tiles &&
            report_field(ledger.report_json(), "once359", "next") == -1, "claim under trim HOLD");
    Drain359 warm(records, 2, control.send(2, 0), 0);
    std::int64_t prepared;
    std::string generation;
    records.read("NPREP1", 2, prepared, generation);
    require(warm.ack <= prepared && prepared <= tick() && generation == generation359,
            "wrong preparation boundary");
    // A held ComputeLease would block this until the test watchdog fired.
    suspend_compute(false);
    resume_compute();
    require(!calls && !stats.attempts && !stats.tiles && !stats.cancelled &&
            report_field(ledger.report_json(), "once359", "next") == 1, "not one pending attempt");
    if (!cancel) {
        const auto grant = control.send(3, 1);
        std::int64_t done, admitted, previous;
        records.read("NRESUME1", 3, done, admitted, previous);
        require(!previous && grant <= admitted && admitted <= entered && entered <= done &&
                entered - grant < 4000000 && calls == 1, "missing or late one-shot callback");
        require(wait_until([&] { return stats.attempts == 1; }, 1000), "miss not accounted");
        Drain359 held(records, 4, control.send(4, 0), tiles);
        require(held.admit == admitted && admitted <= held.submit && held.submit <= entered &&
                held.done == done && done <= held.seen, "HOLD did not attest that attempt");
        // Challenge the spent latch after a new warm ACK, with the cap disabled.
        control.send(5, 1);
        std::this_thread::sleep_for(milliseconds(10));
        Drain359 final(records, 6, control.send(6, 0, true), tiles);
        require(final.admit == admitted && final.submit == held.submit && final.done == done,
                "spent grant changed the last callback");
    }
    stop = true;
    worker.join();
    if (failure) std::rethrow_exception(failure);
    require(!stats.fatal && !stats.errors && ledger.healthy() && records.lines.empty(),
            "unclean engine stop: " + stats.last_error);
    require(calls == !cancel && stats.attempts == !cancel && stats.misses == !cancel &&
            stats.cancelled == cancel && stats.tiles == (cancel ? 0 : tiles), "final accounting");
    require(stats.connections == 1 && !stats.submits && !stats.unknown &&
            pool.count_method("mining.submit") == 0, "unexpected transport activity");
    require(report_field(ledger.report_json(), "once359", "next") == 1, "reserved another attempt");
}
} // namespace

int main(int argc, char** argv) {
    ::alarm(10);
    try {
        require(argc == 1 || (argc == 2 && std::string(argv[1]) == "--stop-at-prep"),
                "usage: engine_once_test [--stop-at-prep]");
        exercise359(argc == 2);
        std::cout << "CPU engine " << (argc == 2 ? "stop at preparation" : "single pulse")
                  << " passed (" << checks << " checks)\n";
        return 0;
    } catch (const std::exception& e) {
        std::cerr << "engine_once_test: " << e.what() << '\n';
        return 1;
    }
}
