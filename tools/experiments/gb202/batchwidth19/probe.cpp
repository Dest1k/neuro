// SPDX-License-Identifier: MIT
#include "cycle.hpp"
#define main miner_engine_reference_main
#include "miner_engine_test.cpp"
#undef main

namespace {
void batchwidth19_probe(std::uint32_t expected_limit, bool verify) {
    using namespace neuro::host;
    using namespace neuro::wire;
    using Clock = std::chrono::steady_clock;
    constexpr std::uint32_t attempt_limit = width19::limit;
    static_assert(batch_limit == 32 && batch_capacity({1536, 5120}) == 32);
    constexpr std::uint32_t series_width =
        static_cast<std::uint32_t>(neuro::pearl::max_attempts);
    static_assert(neuro::pearl::max_attempts == 64, "unexpected series width");
    constexpr std::uint32_t expected_pre_waits = (attempt_limit - 1) / series_width;

    TemporaryDirectory dir;
    const auto path = dir.root / "batchwidth19.ledger";
    const auto notification = notify("window", miss_target());
    const auto before = std::filesystem::path(path.string() + ".before");
    const auto after = std::filesystem::path(path.string() + ".after");
    ScriptPool pool;
    pool.push(notification);
    Coordinator coordinator;
    if (!verify) std::filesystem::copy_file("initial", path);
    MinerLedger ledger(path, "window");
    auto opt = options();
    opt.shape = {1536, 5120};
    opt.defer_a_noise = opt.reserve_group = true;
    opt.result_queue_cap = batch_capacity(opt.shape);
    opt.max_attempts = attempt_limit;
    std::atomic<bool> stop{false};
    EngineStats stats;
    std::uint32_t panels = 0;
    std::uint32_t pre_waits = 0;
    std::uint32_t scan_calls = 0;
    std::uint32_t max_width = 0;
    Clock::time_point measure_begin{};
    Clock::time_point measure_end{};
    bool measuring = false;
    bool measured = false;
    std::uint64_t next_ns = 0;

    opt.scan_batch = [&](std::uint32_t count, const NextPanel& next,
                         const std::function<void()>& before_wait) {
        if (!measuring) {
            measuring = true;
            measure_begin = Clock::now();
        }
        if (!count || count > expected_limit || count > attempt_limit - panels)
            throw std::runtime_error("invalid batch size");
        ++scan_calls;
        if (count > max_width) max_width = count;
        std::uint64_t stamp = 0;
        for (std::uint32_t i = 0; i < count; ++i) {
            const auto next_begin = Clock::now();
            const auto* panel = next();
            next_ns += static_cast<std::uint64_t>(
                std::chrono::duration_cast<std::chrono::nanoseconds>(
                    Clock::now() - next_begin).count());
            if (!panel || panel->signal_attempt != panels % series_width ||
                !panel->signal_stamp)
                throw std::runtime_error("unexpected compact attempt before wait");
            stamp = panel->signal_stamp;
            ++panels;
        }
        const bool more = panels < attempt_limit;
        if (bool(before_wait) != (panels % series_width == 0 && more))
            throw std::runtime_error("wrong compact pre-wait callback boundary");
        if (before_wait) {
            if (verify && panels == 512) std::filesystem::copy_file(path, before);
            before_wait();
            ++pre_waits;
            if (verify && panels == 512) std::filesystem::copy_file(path, after);
        }
        if (verify && panels % series_width == 0) {
            bool stale = false;
            std::vector<std::int8_t> signal;
            try {
                neuro::pearl::copy_cached_signal(
                    stamp, neuro::pearl::max_attempts - 1, signal);
            } catch (const std::invalid_argument&) {
                stale = true;
            }
            if (stale != bool(before_wait))
                throw std::runtime_error("unexpected compact cache reset boundary");
        }
        std::vector<int> misses(count, -1);
        if (!measured && panels == attempt_limit) {
            measure_end = Clock::now();
            measured = true;
        }
        return misses;
    };

    std::thread worker([&] {
        run_miner(coordinator, ledger, pool, miss_result, opt, stop, stats);
    });
    StopJoin join{stop, worker};
    require(wait_until([&] {
                return stats.attempts == attempt_limit || stop.load();
            }, 15000),
            "compact pre-wait scan stalled");
    stop.store(true);
    worker.join();
    require(!stats.fatal && panels == attempt_limit && stats.misses == attempt_limit &&
                stats.attempts == attempt_limit && !stats.cancelled && !stats.submits &&
                pre_waits == expected_pre_waits,
            "pre-wait hook skipped a boundary or consumed extra attempts");
    require(measuring && measured, "batch measurement did not cover all groups");
    require(max_width == expected_limit, "maximum batch width differs from expected limit");
    const std::uint32_t minimum_calls =
        (attempt_limit + expected_limit - 1) / expected_limit;
    require(scan_calls >= minimum_calls && scan_calls <= attempt_limit,
            "unexpected number of scan_batch calls");

    const auto elapsed_ns = static_cast<std::uint64_t>(
        std::chrono::duration_cast<std::chrono::nanoseconds>(
            measure_end - measure_begin).count());

    require(width19::finished == attempt_limit && width19::begin <= measure_begin &&
                measure_end <= width19::end && next_ns <= elapsed_ns, "invalid timing boundaries");
    const auto full_ns = std::chrono::duration_cast<std::chrono::nanoseconds>(
        width19::end - width19::begin).count();
    if (verify) {
        auto job = parse_message(notification).job;
        job.shape = opt.shape;
        const auto stopped = std::filesystem::path(path.string() + ".stopped");
        std::filesystem::copy_file(path, stopped);
        const auto crash_before = MinerLedger(before, "window").claim(job);
        const auto crash_after = MinerLedger(after, "window").claim(job);
        const auto clean = MinerLedger(stopped, "window").claim(job);
        require(crash_before.series == 9 && crash_before.index == 0 &&
                    crash_after.series == 16 && crash_after.index == 0 &&
                    clean.series == 9 && clean.index == 1 && clean.seed == crash_before.seed,
                "pre-wait renewal failed to separate crash coverage from the live prefix");
    } else {
        std::filesystem::copy_file(path, "end-" + std::to_string(expected_limit));
    }

    std::cout << expected_limit << ',' << scan_calls << ',' << max_width << ','
              << panels << ',' << pre_waits << ',' << elapsed_ns << ',' << next_ns << ',' << full_ns
              << '\n';
}
} // namespace

int main(int argc, char** argv) {
    try {
        if (argc == 2 && std::string(argv[1]) == "init") {
            TemporaryDirectory tmp;
            const auto path = tmp.root / "source";
            { MinerLedger fresh(path, "window"); }
            std::filesystem::copy_file(path, "initial");
            return 0;
        }
        const bool verify = argc == 2;
        if (!verify && (argc != 3 || std::string(argv[2]) != "measure"))
            throw std::runtime_error("usage: batchwidth19 init | 1|32 [measure]");
        const std::string limit = argv[1];
        if (limit != "1" && limit != "32")
            throw std::runtime_error("expected batch limit must be 1 or 32");
        batchwidth19_probe(limit == "1" ? 1u : 32u, verify);
        return 0;
    } catch (const std::exception& error) {
        std::cerr << "FAIL " << error.what() << '\n';
        return 1;
    }
}
