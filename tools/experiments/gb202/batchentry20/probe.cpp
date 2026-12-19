// SPDX-License-Identifier: MIT
#define main miner_engine_reference_main
#include "miner_engine_test.cpp"
#undef main

namespace {
void batchentry20_probe(const std::string& mode) {
    using namespace neuro::host;
    using namespace neuro::wire;
    using Clock = std::chrono::steady_clock;
    constexpr std::uint32_t width =
        static_cast<std::uint32_t>(neuro::pearl::max_attempts);
    static_assert(width == 64, "unexpected series width");
    constexpr std::uint32_t warmups = 2;
    constexpr std::uint32_t measured = 16;

    auto job = parse_message(notify("entry", miss_target())).job;
    job.connection = 1;
    job.shape = {1536, 5120};
    const std::function<bool()> allow_launch = [] { return true; };

    std::uint32_t attempt_compute_calls = 0;
    std::uint32_t attempt_compute_signal = 0;
    std::uint32_t attempt_next_calls = 0;
    std::uint32_t attempt_next_signal = 0;
    std::uint32_t attempt_scan_count = 0;
    bool attempt_next_valid = true;

    Compute compute = [&](const neuro::fullk::Input& input) {
        ++attempt_compute_calls;
        attempt_compute_signal = input.signal_attempt;
        return miss_result(input);
    };
    ScanBatch scan = [&](std::uint32_t count, const NextPanel& next) {
        attempt_scan_count = count;
        std::vector<int> misses(count, -1);
        for (std::uint32_t i = 0; i < count; ++i) {
            const auto* panel = next();
            ++attempt_next_calls;
            if (!panel) attempt_next_valid = false;
            else attempt_next_signal = panel->signal_attempt;
        }
        return misses;
    };

    for (std::uint32_t series = 0; series < warmups + measured; ++series) {
        Seed seed{};
        for (std::size_t i = 0; i < seed.size(); ++i)
            seed[i] = static_cast<std::uint8_t>((series * 131u + i * 17u + 5u) & 0xffu);
        Coordinator coordinator;
        const auto ticket = coordinator.publish(job);
        std::uint64_t first_ns = 0;
        std::uint64_t rest_ns = 0;
        std::uint32_t series_panels = 0;
        for (std::uint32_t index = 0; index < width; ++index) {
            attempt_compute_calls = 0;
            attempt_compute_signal = 0;
            attempt_next_calls = 0;
            attempt_next_signal = 0;
            attempt_scan_count = 0;
            attempt_next_valid = true;
            std::uint64_t elapsed_ns = 0;
            if (mode == "single") {
                const auto start = Clock::now();
                const auto result = coordinator.run_attempt(
                    ticket, seed, index, compute, {}, true, allow_launch);
                elapsed_ns = static_cast<std::uint64_t>(
                    std::chrono::duration_cast<std::chrono::nanoseconds>(
                        Clock::now() - start).count());
                require(attempt_compute_calls == 1 && attempt_compute_signal == index,
                        "unexpected single compute panel count or order");
                require(result.status == neuro::host::Status::miss,
                        "single attempt did not finish as miss");
                series_panels += attempt_compute_calls;
            } else {
                const auto start = Clock::now();
                const auto results = coordinator.run_batch(
                    ticket, seed, index, 1, scan, compute, allow_launch);
                elapsed_ns = static_cast<std::uint64_t>(
                    std::chrono::duration_cast<std::chrono::nanoseconds>(
                        Clock::now() - start).count());
                require(attempt_scan_count == 1 && !attempt_compute_calls,
                        "unexpected batch count or miss replay");
                require(attempt_next_calls == 1 && attempt_next_valid &&
                            attempt_next_signal == index,
                        "unexpected batch panel count or order");
                require(results.size() == 1, "run_batch returned the wrong result count");
                require(results.front().status == neuro::host::Status::miss,
                        "batch attempt did not finish as miss");
                series_panels += attempt_next_calls;
            }
            if (index == 0) first_ns = elapsed_ns;
            else rest_ns += elapsed_ns;
        }
        require(series_panels == width, "series panel count changed");
        require(coordinator.series_complete(ticket), "series did not finish completely");
        if (series >= warmups)
            std::cout << mode << ',' << series << ',' << first_ns << ',' << rest_ns
                      << ',' << series_panels << '\n';
    }
}
} // namespace

int main(int argc, char** argv) {
    try {
        if (argc != 2) throw std::runtime_error("usage: batchentry20 single|batch");
        const std::string mode = argv[1];
        if (mode != "single" && mode != "batch")
            throw std::runtime_error("mode must be single or batch");
        batchentry20_probe(mode);
        return 0;
    } catch (const std::exception& error) {
        std::cerr << "FAIL " << error.what() << '\n';
        return 1;
    }
}
