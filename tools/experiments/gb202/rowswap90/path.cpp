// SPDX-License-Identifier: MIT
// Time the real host path. No execution backend or proof result.
#include "fixture.hpp"
#include <chrono>
#include <iostream>

int main() {
    using namespace neuro;
    using namespace neuro::host;
    using Clock = std::chrono::steady_clock;
    const auto job = job90();
    const auto seed = seed90();
    Coordinator c;
    Clock::time_point end;
    const Checkpoint stop = [&](Stage stage, const Ticket&) {
        if (stage == Stage::after_compute) {
            end = Clock::now();
            c.invalidate();
        }
    };
    const Compute consume = [](const fullk::Input& x) {
        assert(x.signal_rows.size() == x.signal_attempt + 1);
        assert(x.signal_rows.back() == x.changed_row);
        return fullk::Result{};
    };
    const std::function<bool()> permit = [] { return true; };
    constexpr int cycles = 16;
    std::chrono::nanoseconds elapsed{};
    unsigned count = 0;
    for (int run = -1; run < cycles; ++run) {
        for (std::uint32_t i = 0; i < pearl::max_attempts; ++i) {
            const auto t = c.publish(job);
            c.restore_progress(t, seed, i);
            end = {};
            const auto start = Clock::now();
            auto r = c.run_attempt(t, seed, i, consume, stop, true, permit);
            assert(end > start && r.status == Status::cancelled && !r.share);
            if (run >= 0 && i != 0) {
                elapsed += std::chrono::duration_cast<std::chrono::nanoseconds>(end - start);
                ++count;
            }
        }
    }
    assert(count == 1008);
    std::cout << static_cast<double>(elapsed.count()) / count << '\n';
}
