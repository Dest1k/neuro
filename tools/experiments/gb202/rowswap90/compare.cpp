// SPDX-License-Identifier: MIT
// Same panel_for code for both arms. Excludes preparation, admission and arithmetic.
#include "fixture.hpp"
#include "native/host/mining_job.cpp"
#include <chrono>
#include <iostream>

namespace {
using namespace neuro;
using namespace neuro::host;
struct Sample { Ticket t; pearl::PreparedInput p; };
using Series = std::array<Sample, pearl::max_attempts>;

__attribute__((noinline)) double measure(Series& cases, bool transfer) {
    constexpr int loops = 512;
    using Clock = std::chrono::steady_clock;
    const auto start = Clock::now();
    for (int i = 0; i < loops; ++i) {
        for (auto& s : cases) {
            auto input = panel_for(s.t, s.p, transfer);
            // The complete input must be observable, even without an actual device.
            asm volatile("" : : "r"(&input) : "memory");
            s.p.signal_a.swap(input.signal_a);
            if (transfer) s.p.mutation_rows.swap(input.signal_rows);
        }
    }
    const auto elapsed = std::chrono::duration<double, std::nano>(Clock::now() - start);
    return elapsed.count() / (loops * cases.size());
}
}

int main() {
    Coordinator c;
    const auto ticket = c.publish(job90());
    Series series;
    std::array<std::vector<int>, pearl::max_attempts> original;
    for (std::uint32_t i = 0; i < series.size(); ++i) {
        auto& s = series[i];
        s.t = ticket;
        s.t.attempt = std::make_shared<const AttemptIdentity>(AttemptIdentity{seed90(), i});
        s.p = pearl::prepare_zero_b(request_for(s.t, true));
        assert(s.p.signal_a.size() == fullk::inner && s.p.mutation_rows.size() == i + 1);
        original[i] = s.p.mutation_rows;
        const auto* initial = s.p.mutation_rows.data();
        for (bool transfer : {false, true}) {
            auto panel = panel_for(s.t, s.p, transfer);
            assert(panel.signal_rows == original[i] && (panel.signal_rows.data() == initial) == transfer);
            s.p.signal_a.swap(panel.signal_a);
            if (transfer) s.p.mutation_rows.swap(panel.signal_rows);
            assert(s.p.mutation_rows.data() == initial);
        }
    }
    assert(original[45][8] == 638 && original[45][45] == 638);
    std::cout << "first,copy_ns,swap_ns\n";
    for (int round = -4; round < 96; ++round) {
        const bool reverse = round % 2 != 0;
        const auto a = measure(series, reverse);
        const auto b = measure(series, !reverse);
        for (std::size_t n = 0; n < series.size(); ++n)
            assert(series[n].p.mutation_rows == original[n] && series[n].p.signal_a.size() == fullk::inner);
        if (round >= 0)
            std::cout << (reverse ? "swap" : "copy") << ',' << (reverse ? b : a)
                      << ',' << (reverse ? a : b) << '\n';
    }
}
