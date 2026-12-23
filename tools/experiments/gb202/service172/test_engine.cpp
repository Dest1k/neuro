// SPDX-License-Identifier: MIT
#include <iomanip>
#define main service172_unused_engine_suite
#include "../../../../native/tests/miner_engine_test.cpp"
#undef main

namespace {
using namespace neuro;
using namespace neuro::host;
using Clock = std::chrono::steady_clock;
std::atomic<std::int64_t> cancel_service_ns{0}, scan_ns{0};
std::atomic<unsigned> cancel_ops{0};

struct Control {
    int fd[2];
    std::atomic<std::int64_t> first_hold_ns{0};
    Control() { require(::pipe(fd) == 0, "control pipe"); }
    ~Control() { ::close(fd[0]); ::close(fd[1]); }
    void send(unsigned seq) {
        using namespace std::chrono;
        if (seq == 3 && first_hold_ns.load() == 0)
            first_hold_ns = duration_cast<nanoseconds>(Clock::now().time_since_epoch()).count();
        const auto ms = duration_cast<milliseconds>(system_clock::now().time_since_epoch()).count();
        const auto line = "NIF1 " + std::to_string(ms) + " " + std::to_string(seq)
                        + (seq == 1 ? " 0 1\n" : seq % 2 ? " 0 0\n" : " 1000 0\n");
        require(::write(fd[1], line.data(), line.size()) == static_cast<ssize_t>(line.size()),
                "control write failed");
    }
};

struct Events : std::stringbuf {
    std::atomic<unsigned> flushed{0};
    std::atomic<int> last_ack_seq{0};
    std::atomic<std::int64_t> last_ack_ns{0};
    int sync() override {
        ++flushed;
        const auto text = str();
        const auto at = text.rfind("NDRAIN2 ");
        if (at != std::string::npos) {
            std::istringstream input(text.substr(at));
            std::string tag;
            int seq = 0;
            input >> tag >> seq;
            last_ack_seq = seq;
            last_ack_ns = std::chrono::duration_cast<std::chrono::nanoseconds>(
                Clock::now().time_since_epoch()).count();
        }
        return 0;
    }
};

struct Metrics {
    std::int64_t total = 0, cancel = 0, request = 0, scan = 0;
    unsigned ops = 0, misses = 0, cancelled = 0;
};

void emit(const Metrics& m, bool baseline, const char* scenario) {
    std::cout << std::fixed << std::setprecision(6)
              << "{\"variant\":\"" << (baseline ? "ordinary" : "recur163")
              << "\",\"scenario\":\"" << scenario
              << "\",\"total_window_ns\":" << m.total
              << ",\"cancel_service_ns\":" << m.cancel
              << ",\"request_wait_ns\":" << m.request
              << ",\"scan_ns\":" << m.scan
              << ",\"cancel_ops\":" << m.ops
              << ",\"misses\":" << m.misses << ",\"cancelled\":" << m.cancelled
              << ",\"cancel_service_ratio\":" << (m.total ? double(m.cancel) / m.total : 0.)
              << ",\"request_wait_ratio\":" << (m.total ? double(m.request) / m.total : 0.)
              << "}\n";
}

void exercise_no_hold(bool baseline) {
    TemporaryDirectory dir;
    ScriptPool pool;
    pool.push(notify("service172", miss_target()));
    Coordinator coordinator;
    MinerLedger ledger(dir.root / "batch.ledger", "service172");
    EngineStats stats;
    auto opt = options();
    opt.shape = {1536, 5120};
    opt.defer_a_noise = opt.reserve_group = true;
    opt.result_queue_cap = 16;
    opt.max_attempts = 64;
    cancel_service_ns = 0;
    scan_ns = 0;
    cancel_ops = 0;
    opt.scan_batch = [&](std::uint32_t count, const NextPanel& next,
                         const std::function<void()>&) {
        const auto begin = Clock::now();
        require(count == 16, "no-HOLD width changed");
        for (unsigned i = 0; i < 16; ++i) require(next() != nullptr, "no-HOLD panel missing");
        scan_ns += std::chrono::duration_cast<std::chrono::nanoseconds>(Clock::now() - begin).count();
        return std::vector<int>(16, -1);
    };
    std::atomic<bool> stop{false};
    const auto begin = Clock::now();
    std::thread worker([&] { run_miner(coordinator, ledger, pool, miss_result, opt, stop, stats); });
    StopJoin join{stop, worker};
    if (!wait_until([&] { return stats.attempts == 64; }, 10000))
        throw std::runtime_error("no-HOLD did not finish: attempts="
                + std::to_string(stats.attempts.load()) + " error=" + stats.last_error
                + " report=" + ledger.report_json());
    const auto total = std::chrono::duration_cast<std::chrono::nanoseconds>(Clock::now() - begin).count();
    stop = true;
    join.worker.join();
    const auto folded = ledger.folded();
    require(!stats.fatal && !stats.errors && folded.misses == 64 && !folded.cancelled
            && !folded.interrupted && !folded.errors && !cancel_ops.load(), "no-HOLD accounting changed");
    emit({total, 0, 0, scan_ns.load(), 0, 64, 0}, baseline, "no_hold");
}

void exercise_one(bool baseline) {
    TemporaryDirectory dir;
    Control control;
    Events records;
    std::ostream events(&records);
    EngineStats stats;
    const std::string generation(32, 'd');
    InferenceGate gate({}, stats.inference_duty, nullptr, &events, control.fd[0], &stats.tiles, generation);
    std::atomic<bool> stop{false};
    control.send(1);
    control.send(2);
    require(gate.wait(stop), "initial grant was not admitted");
    cancel_service_ns = 0;
    scan_ns = 0;
    cancel_ops = 0;

    auto value = parse_message(notify("service172", miss_target())).job;
    value.connection = 1;
    value.gzip = false;
    value.shape = {1536, 5120};
    MinerLedger ledger(dir.root / "batch.ledger", "service172");
    const auto plan = ledger.claim(value);
    const auto begin = Clock::now();
    for (std::uint32_t i = 0; i < 64; ++i) ledger.reserve_attempt(plan.series, i, true);
    for (std::uint32_t i = 0; i < 57; ++i) ledger.finish(plan.series, i, AttemptOutcome::miss);

    const auto panel = gate.begin_panel();
    control.send(3);
    gate.finish(panel);
    stats.tiles.store(57 * fullk::tile_count(value.shape));
    gate.confirm_attempt(true);
    if (baseline) {
        for (std::uint32_t i = 57; i < 64; ++i)
            ledger.finish(plan.series, i, AttemptOutcome::cancelled);
    } else {
        ledger.cancel_suffix(plan.series, 57, 64);
    }
    const auto total = std::chrono::duration_cast<std::chrono::nanoseconds>(Clock::now() - begin).count();
    const auto folded = ledger.folded();
    const auto expected_ops = baseline ? 7u : 1u;
    require(folded.misses == 57 && folded.cancelled == 7 && !folded.interrupted
            && !folded.errors && cancel_ops == expected_ops, "one-HOLD model accounting changed");
    emit({total, cancel_service_ns.load(), records.last_ack_ns.load() - control.first_hold_ns.load(),
          0, cancel_ops.load(), 57, 7}, baseline, "one_hold");
}

void exercise_repeated(bool baseline) {
    TemporaryDirectory dir;
    ScriptPool pool;
    pool.push(notify("service172", miss_target()));
    Coordinator coordinator;
    MinerLedger ledger(dir.root / "batch.ledger", "service172");
    EngineStats stats;
    Control control;
    Events records;
    std::ostream events(&records);
    const std::string generation(32, 'd');
    InferenceGate gate({}, stats.inference_duty, nullptr, &events, control.fd[0], &stats.tiles, generation);
    auto opt = options();
    opt.gate = &gate;
    opt.shape = {1536, 5120};
    opt.defer_a_noise = opt.reserve_group = true;
    opt.result_queue_cap = 32;
    opt.max_attempts = 0;
    const std::uint64_t tiles = neuro::fullk::tile_count(opt.shape);
    cancel_service_ns = 0;
    scan_ns = 0;
    cancel_ops = 0;
    unsigned scans = 0;
    opt.scan_batch = [&](std::uint32_t count, const NextPanel& next,
                         const std::function<void()>& pending) {
        const auto begin = Clock::now();
        const unsigned n = scans++;
        require(n < 4 && count == 16 && !pending
                && report_field(ledger.report_json(), "service172", "next") == int(16 * (n + 1)),
                "repeated reservation changed");
        for (unsigned i = 0; i < 9; ++i) {
            const auto* panel = next();
            require(panel && panel->signal_attempt == 16 * n + i, "repeated panel index changed");
        }
        control.send(2 * n + 3);
        require(next() == nullptr && records.flushed == 2 * n + 1,
                "repeated HOLD admitted work or acknowledged early");
        scan_ns += std::chrono::duration_cast<std::chrono::nanoseconds>(Clock::now() - begin).count();
        return std::vector<int>(9, -1);
    };
    std::atomic<bool> stop{false}, returned{false};
    std::exception_ptr failure;
    control.send(1);
    const auto begin = Clock::now();
    std::thread worker([&] {
        try { run_miner(coordinator, ledger, pool, miss_result, opt, stop, stats); }
        catch (...) { failure = std::current_exception(); }
        returned = true;
    });
    StopJoin join{stop, worker};
    for (unsigned n = 0; n <= 4; ++n) {
        require(wait_until([&] {
            return returned || (records.flushed == 2 * n + 1 && stats.inference_duty == 0 &&
                   stats.jobs && stats.attempts == 9 * n && stats.misses == 9 * n &&
                   stats.cancelled == 7 * n && stats.tiles == tiles * 9 * n);
        }, 5000), "repeated accounting did not settle");
        if (returned) break;
        if (n < 4) control.send(2 * n + 2);
    }
    const auto total = std::chrono::duration_cast<std::chrono::nanoseconds>(Clock::now() - begin).count();
    stop = true;
    worker.join();
    if (failure) std::rethrow_exception(failure);
    const auto folded = ledger.folded();
    const auto expected_ops = baseline ? 22u : 4u;
    require(!stats.fatal && !stats.errors && scans == 4 && folded.misses == 36
            && folded.cancelled == 28 && !folded.interrupted && !folded.errors
            && cancel_ops == expected_ops, "repeated accounting changed");
    emit({total, cancel_service_ns.load(), records.last_ack_ns.load() - control.first_hold_ns.load(),
          scan_ns.load(), cancel_ops.load(), 36, 28}, baseline, "repeated_upper");
}
} // namespace

extern "C" {
void __real__ZN5neuro4host11MinerLedger6finishEmjNS0_14AttemptOutcomeE(
    neuro::host::MinerLedger*, std::uint64_t, std::uint32_t, neuro::host::AttemptOutcome);
void __real__ZN5neuro4host11MinerLedger13cancel_suffixEmjj(
    neuro::host::MinerLedger*, std::uint64_t, std::uint32_t, std::uint32_t);

void __wrap__ZN5neuro4host11MinerLedger6finishEmjNS0_14AttemptOutcomeE(
    neuro::host::MinerLedger* self, std::uint64_t series, std::uint32_t index,
    neuro::host::AttemptOutcome outcome) {
    if (outcome != neuro::host::AttemptOutcome::cancelled) {
        __real__ZN5neuro4host11MinerLedger6finishEmjNS0_14AttemptOutcomeE(self, series, index, outcome);
        return;
    }
    ++cancel_ops;
    const auto begin = Clock::now();
    __real__ZN5neuro4host11MinerLedger6finishEmjNS0_14AttemptOutcomeE(self, series, index, outcome);
    cancel_service_ns += std::chrono::duration_cast<std::chrono::nanoseconds>(Clock::now() - begin).count();
}

void __wrap__ZN5neuro4host11MinerLedger13cancel_suffixEmjj(
    neuro::host::MinerLedger* self, std::uint64_t series, std::uint32_t first, std::uint32_t end) {
    ++cancel_ops;
    const auto begin = Clock::now();
    __real__ZN5neuro4host11MinerLedger13cancel_suffixEmjj(self, series, first, end);
    cancel_service_ns += std::chrono::duration_cast<std::chrono::nanoseconds>(Clock::now() - begin).count();
}
}

int main(int argc, char** argv) {
    try {
        require(argc == 2, "usage: test_engine ordinary|recur163");
        const bool baseline = std::string(argv[1]) == "ordinary";
        require(baseline || std::string(argv[1]) == "recur163", "usage: test_engine ordinary|recur163");
        exercise_no_hold(baseline);
        std::cerr << "SERVICE172 begin " << (baseline ? "ordinary" : "recur163") << " one_hold\n";
        exercise_one(baseline);
        std::cerr << "SERVICE172 begin " << (baseline ? "ordinary" : "recur163") << " repeated_upper\n";
        exercise_repeated(baseline);
        return 0;
    } catch (const std::exception& error) {
        std::cerr << "SERVICE172: " << error.what() << '\n';
        return 1;
    }
}
