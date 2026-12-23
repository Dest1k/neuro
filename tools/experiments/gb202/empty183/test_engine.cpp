// SPDX-License-Identifier: MIT
#define main empty183_unused_engine_suite
#include "../../../../native/tests/miner_engine_test.cpp"
#undef main

namespace {
using namespace neuro;
using namespace neuro::host;
// Keep the two paths independent of predictions printed by the harness.
std::atomic<unsigned> singles{0}, groups{0}, renames{0}, fsyncs{0};
std::atomic<bool> hold_flushed{false}, before_ack{false};

struct Control {
    int fd[2];
    Control() { require(::pipe(fd) == 0, "control pipe"); }
    ~Control() { ::close(fd[0]); ::close(fd[1]); }
    void send(int seq, int duty) {
        using namespace std::chrono;
        const auto ms = duration_cast<milliseconds>(system_clock::now().time_since_epoch()).count();
        const auto line = "NIF1 " + std::to_string(ms) + " " + std::to_string(seq)
                        + " " + std::to_string(duty) + (seq == 1 ? " 1\n" : " 0\n");
        require(::write(fd[1], line.data(), line.size()) == static_cast<ssize_t>(line.size()),
                "control write failed");
    }
};

struct Events : std::stringbuf {
    std::atomic<int> last_ack_seq{0};
    std::atomic<std::uint64_t> last_ack_tiles{0};
    std::string last_ack_generation;
    int sync() override {
        const auto text = str();
        const auto at = text.rfind("NDRAIN2 ");
        if (at != std::string::npos) {
            std::istringstream input(text.substr(at));
            std::string tag, generation;
            int seq;
            std::int64_t seen, admitted, submit, done, ack;
            std::uint64_t tiles;
            require(bool(input >> tag >> seq >> seen >> admitted >> submit >> done >> ack
                    >> tiles >> generation), "malformed NDRAIN2");
            if (seq > last_ack_seq) {
                last_ack_seq = seq;
                last_ack_tiles = tiles;
                last_ack_generation = generation;
                if (seq == 3) hold_flushed = true;
            }
        }
        return 0;
    }
};

void exercise(bool baseline, bool after_full) {
    TemporaryDirectory dir;
    ScriptPool pool;
    pool.push(notify("empty183", miss_target()));
    Coordinator coordinator;
    MinerLedger ledger(dir.root / "batch.ledger", "empty183");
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
    singles = groups = renames = fsyncs = 0;
    hold_flushed = before_ack = false;
    unsigned scans = 0;
    opt.scan_batch = [&](std::uint32_t count, const NextPanel& next,
                         const std::function<void()>& pending) {
        const unsigned n = scans++;
        require(count == 16 && !pending, "empty scenario changed batch width");
        if (after_full && n == 0) {
            for (unsigned i = 0; i < 16; ++i) {
                const auto* panel = next();
                require(panel && panel->signal_attempt == i, "full prefix changed");
            }
            return std::vector<int>(16, -1);
        }
        require(n == unsigned(after_full), "empty HOLD continued after the empty batch");
        records.str(std::string{});
        events.clear();
        records.last_ack_seq = 0;
        control.send(3, 0);
        require(next() == nullptr, "HOLD before first panel was not closed");
        singles = groups = renames = fsyncs = 0;
        return std::vector<int>{};
    };

    std::atomic<bool> stop{false}, returned{false};
    std::exception_ptr failure;
    control.send(1, 0);
    std::thread worker([&] {
        try { run_miner(coordinator, ledger, pool, miss_result, opt, stop, stats); }
        catch (...) { failure = std::current_exception(); }
        returned = true;
    });
    StopJoin join{stop, worker};
    require(wait_until([&] { return returned || stats.inference_duty == 0; }, 5000),
            "initial pause was not consumed");
    control.send(2, 1000);
    require(wait_until([&] {
        return returned || (records.last_ack_seq == 3 && stats.cancelled >= 16);
    }, 5000), "empty HOLD was not acknowledged");
    stop = true;
    worker.join();
    if (failure) std::rethrow_exception(failure);

    const auto next_index = report_field(ledger.report_json(), "empty183", "next");
    const bool resumed = records.str().find("NRESUME1") != std::string::npos;
    const auto expected_attempts = after_full ? 16u : 0u;
    const auto expected_next = after_full ? 32u : 16u;
    const auto expected_ops = after_full && !baseline ? 1u : 16u;
    const auto expected_suffix = after_full && !baseline ? 1u : 0u;
    const auto expected_finish = after_full && baseline ? 16u : after_full ? 0u : 16u;
    require(!stats.fatal && !stats.errors && scans == after_full + 1
            && stats.attempts == expected_attempts && stats.misses == expected_attempts
            && stats.cancelled == 16 && stats.tiles == expected_attempts * tiles
            && !stats.submits && next_index == int(expected_next)
            && ledger.healthy(), "empty HOLD accounting changed: " + stats.last_error);
    require(records.last_ack_seq == 3 && records.last_ack_tiles == expected_attempts * tiles
            && records.last_ack_generation == generation, "empty HOLD ACK has unexpected cumulative work");
    require(!resumed,
            "empty discard produced a resumption without useful work");
    require(hold_flushed && !before_ack, "ledger cancellation preceded HOLD acknowledgment");
    require(singles == expected_finish && groups == expected_suffix
            && renames == expected_ops && fsyncs == 2 * expected_ops,
            "empty cancellation checkpoint count changed");
    std::cout << "{\"variant\":\"" << (baseline ? "ordinary" : "recur163")
              << "\",\"scenario\":\"" << (after_full ? "after_full" : "series_start")
              << "\",\"finish_cancelled_calls\":" << singles.load()
              << ",\"cancel_suffix_calls\":" << groups.load()
              << ",\"rename_calls\":" << renames.load()
              << ",\"fsync_calls\":" << fsyncs.load()
              << ",\"attempts\":" << stats.attempts.load()
              << ",\"misses\":" << stats.misses.load()
              << ",\"cancelled\":" << stats.cancelled.load()
              << ",\"tiles\":" << stats.tiles.load()
              << ",\"next\":" << next_index
              << ",\"ack_tiles\":" << records.last_ack_tiles.load()
              << ",\"has_resume\":" << (resumed ? "true" : "false") << "}\n";
}
} // namespace

extern "C" {
void __real__ZN5neuro4host11MinerLedger6finishEmjNS0_14AttemptOutcomeE(
    MinerLedger*, std::uint64_t, std::uint32_t, AttemptOutcome);
void __real__ZN5neuro4host11MinerLedger13cancel_suffixEmjj(
    MinerLedger*, std::uint64_t, std::uint32_t, std::uint32_t);
int __real_rename(const char*, const char*);
int __real_fsync(int);

void __wrap__ZN5neuro4host11MinerLedger6finishEmjNS0_14AttemptOutcomeE(
    MinerLedger* self, std::uint64_t series, std::uint32_t index, AttemptOutcome outcome) {
    if (outcome != AttemptOutcome::cancelled) {
        __real__ZN5neuro4host11MinerLedger6finishEmjNS0_14AttemptOutcomeE(self, series, index, outcome);
        return;
    }
    if (!hold_flushed) before_ack = true;
    ++singles;
    __real__ZN5neuro4host11MinerLedger6finishEmjNS0_14AttemptOutcomeE(self, series, index, outcome);
}
void __wrap__ZN5neuro4host11MinerLedger13cancel_suffixEmjj(
    MinerLedger* self, std::uint64_t series, std::uint32_t first, std::uint32_t end) {
    if (!hold_flushed) before_ack = true;
    ++groups;
    __real__ZN5neuro4host11MinerLedger13cancel_suffixEmjj(self, series, first, end);
}
int __wrap_rename(const char* from, const char* to) {
    ++renames;
    return __real_rename(from, to);
}
int __wrap_fsync(int fd) {
    ++fsyncs;
    return __real_fsync(fd);
}
}

int main(int argc, char** argv) {
    try {
        require(argc == 2, "usage: test_engine ordinary|recur163");
        const bool baseline = std::string(argv[1]) == "ordinary";
        require(baseline || std::string(argv[1]) == "recur163", "usage: test_engine ordinary|recur163");
        exercise(baseline, false);
        exercise(baseline, true);
        return 0;
    } catch (const std::exception& error) {
        std::cerr << "EMPTY183: " << error.what() << '\n';
        return 1;
    }
}
