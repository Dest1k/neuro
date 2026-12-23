// SPDX-License-Identifier: MIT
// Linux CPU fixture. Link with -Wl,--wrap=fsync,--wrap=rename.
#define main recur163_unused_engine_suite
#include "../../../../native/tests/miner_engine_test.cpp"
#undef main

namespace {
std::atomic<unsigned> sync_calls{0}, rename_calls{0};

struct Control {
    int fd[2];
    Control() { require(::pipe(fd) == 0, "control pipe"); }
    ~Control() { ::close(fd[0]); ::close(fd[1]); }
    void send(unsigned seq) const {
        using namespace std::chrono;
        const auto ms = duration_cast<milliseconds>(system_clock::now().time_since_epoch()).count();
        const auto line = "NIF1 " + std::to_string(ms) + " " + std::to_string(seq)
                        + (seq == 1 ? " 0 1\n" : seq % 2 ? " 0 0\n" : " 1000 0\n");
        if (::write(fd[1], line.data(), line.size()) != static_cast<ssize_t>(line.size()))
            throw std::runtime_error("short control write");
    }
};

struct Events : std::stringbuf {
    std::atomic<unsigned> flushed{0};
    int sync() override { ++flushed; return 0; }
};

void exercise(bool baseline) {
    TemporaryDirectory dir;
    ScriptPool pool;
    pool.push(notify("recur163", miss_target()));
    Coordinator coordinator;
    MinerLedger ledger(dir.root / "batch.ledger", "recur163");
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
    opt.max_attempts = 0; // A cap of 36 would truncate the last reservation.
    const std::uint64_t tiles = neuro::fullk::tile_count(opt.shape);
    unsigned scans = 0;
    opt.scan_batch = [&](std::uint32_t count, const NextPanel& next,
                         const std::function<void()>& pending) {
        const unsigned n = scans++;
        if (n >= 4 || count != 16 || pending ||
            report_field(ledger.report_json(), "recur163", "next") != int(16 * (n + 1)))
            throw std::runtime_error("wrong reservation");
        for (unsigned i = 0; i < 9; ++i) {
            const auto* panel = next();
            if (!panel || panel->signal_attempt != 16 * n + i)
                throw std::runtime_error("wrong panel index");
        }
        control.send(2 * n + 3);
        if (next() || records.flushed != 2 * n + 1)
            throw std::runtime_error("issued after HOLD or premature drain");
        // Exclude claim and reserve_attempt. No further grant until settlement.
        sync_calls = 0;
        rename_calls = 0;
        return std::vector<int>(9, -1);
    };

    std::atomic<bool> stop{false}, returned{false};
    std::exception_ptr failure;
    control.send(1);
    std::thread worker([&] {
        try { run_miner(coordinator, ledger, pool, miss_result, opt, stop, stats); }
        catch (...) { failure = std::current_exception(); }
        returned = true;
    });
    StopJoin join{stop, worker};
    unsigned syncs = 0, renames = 0;
    for (unsigned n = 0; n <= 4; ++n) {
        // The drain event can precede ledger settlement. Wait for both.
        require(wait_until([&] {
            return returned || (records.flushed == 2 * n + 1 && stats.inference_duty == 0 &&
                   stats.jobs && stats.attempts == 9 * n && stats.misses == 9 * n &&
                   stats.cancelled == 7 * n && stats.tiles == tiles * 9 * n);
        }, 5000), "missing HOLD or unsettled group");
        if (returned) break;
        if (n) {
            const auto folded = ledger.folded(); // Synchronize with the ledger writer.
            require(folded.misses == (n == 4 ? 36u : 0u) &&
                    folded.cancelled == (n == 4 ? 28u : 0u), "wrong fold boundary");
            const auto s = sync_calls.load(), r = rename_calls.load();
            std::cout << "tail=" << n << " fsync=" << s << " rename=" << r << '\n';
            const unsigned expected = baseline && n > 1 ? 7 : 1;
            require(r == expected && s == 2 * expected, "wrong tail checkpoint count");
            syncs += s;
            renames += r;
        }
        if (n < 4) control.send(2 * n + 2);
    }
    stop = true;
    worker.join();
    if (failure) std::rethrow_exception(failure);
    require(!stats.fatal && !stats.errors, "engine error: " + stats.last_error);
    const auto totals = ledger.folded();
    require(scans == 4 && records.flushed == 9 && stats.jobs == 1 && !stats.submits &&
            stats.attempts == 36 && stats.misses == 36 && stats.cancelled == 28 &&
            stats.tiles == tiles * 36 && totals.misses == 36 && totals.cancelled == 28 &&
            !totals.interrupted && !totals.errors, "wrong series accounting");
    require(renames == (baseline ? 22u : 4u) && syncs == 2 * renames, "missing settlement");
    std::cout << "RECUR163 PASS " << (baseline ? "baseline" : "patch")
              << " misses=" << totals.misses << " cancelled=" << totals.cancelled
              << " fsync=" << syncs << " rename=" << renames << '\n';
}
} // namespace

extern "C" {
int __real_rename(const char*, const char*);
int __real_fsync(int);
int __wrap_rename(const char* from, const char* to) {
    ++rename_calls;
    return __real_rename(from, to);
}
int __wrap_fsync(int fd) {
    ++sync_calls;
    return __real_fsync(fd);
}
}

int main(int argc, char** argv) {
    try {
        require(argc == 2 && (std::string(argv[1]) == "baseline" || std::string(argv[1]) == "patch"),
                "usage: test_engine baseline|patch");
        exercise(std::string(argv[1]) == "baseline");
        return 0;
    } catch (const std::exception& e) {
        std::cerr << e.what() << '\n';
        return 1;
    }
}
