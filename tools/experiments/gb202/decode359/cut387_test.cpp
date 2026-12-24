// SPDX-License-Identifier: MIT
// Synthetic single-consumer telemetry. No worker or device control.
#include "cut387.hpp"

#include <algorithm>
#include <array>
#include <chrono>
#include <cstdint>
#include <cstdlib>
#include <iostream>
#include <limits>
#include <string_view>

using Count = std::size_t;
constexpr Count maximum = std::numeric_limits<Count>::max();

static void check(bool ok, int line) {
    if (!ok) {
        std::cerr << "CUTREAD387 failed at line " << line << '\n';
        std::abort();
    }
}
#define CHECK(expr) check((expr), __LINE__)

enum class Stop { never, before, fetching, consuming };

static void scenario(Count budget, Count available, Stop stop, Count at,
                     Count expected_reads, Count expected_used) {
    std::atomic<bool> revoked{false};
    auto revoke = [&]() noexcept { revoked.store(true, std::memory_order_release); };
    Count reads = 0, used = 0;
    auto next = [&]() noexcept {
        CHECK(reads == used && reads < expected_reads);
        ++reads;
        if (stop == Stop::fetching && reads == at) revoke();
        return reads <= available;
    };
    auto consume = [&]() noexcept {
        CHECK(reads == used + 1 && used < expected_used);
        ++used;
        if (stop == Stop::consuming && used == at) revoke();
    };
    static_assert(noexcept(cut387(revoked, budget, next, consume)));
    if (stop == Stop::before) revoke();
    CHECK(cut387(revoked, budget, next, consume) == expected_used);
    CHECK(used == expected_used && reads == expected_reads);
    if (revoked.load()) CHECK(cut387(revoked, maximum, next, consume) == 0);
}

static void boundaries() {
    scenario(0, 1, Stop::never, 0, 0, 0);
    scenario(maximum, 1, Stop::before, 0, 0, 0);
    scenario(maximum, 0, Stop::never, 0, 1, 0);
    scenario(maximum, 3, Stop::never, 0, 4, 3);
    scenario(1, 2, Stop::never, 0, 1, 1);
    scenario(65536, 65536, Stop::never, 0, 65536, 65536);
    for (Count i = 1; i <= 256; ++i) {
        // Revocation seen after next drops its record. An ongoing consume finishes.
        scenario(256, 256, Stop::fetching, i, i, i - 1);
        scenario(256, 256, Stop::consuming, i, i, i);
    }
}

static void benchmark(bool empty) {
    using Clock = std::chrono::steady_clock;
    constexpr Count n = 65536;
    std::array<double, 31> samples{};
    std::atomic<bool> revoked{false};
    // Keep an actual read in both inlined next callbacks even for empty input.
    volatile bool ready = !empty;
    std::uint64_t checksum = 0;
    for (Count round = 0; round <= samples.size(); ++round) {
        std::uint64_t sum = 0;
        Count used = 0;
        auto next = [&]() noexcept { return ready; };
        auto consume = [&]() noexcept { sum += ++used; };
        auto start = Clock::now();
        Count returned = 0;
        if (empty) {
            for (Count i = 0; i < n; ++i) returned += cut387(revoked, n, next, consume);
        } else {
            returned = cut387(revoked, n, next, consume);
        }
        volatile std::uint64_t sink = sum + returned;
        auto elapsed = std::chrono::duration<double, std::nano>(Clock::now() - start);
        CHECK(returned == used && used == (empty ? 0 : n));
        CHECK(sum == std::uint64_t(used) * (used + 1) / 2);
        checksum += sink;
        if (round) samples[round - 1] = elapsed.count() / n;
    }
    std::sort(samples.begin(), samples.end());
    std::cout << (empty ? "empty ns/call" : "full ns/record")
              << " 31 x 65536 min " << samples.front() << " median " << samples[15]
              << " max " << samples.back() << " checksum " << checksum << '\n';
}

int main(int argc, char** argv) {
    if (argc > 2 || (argc == 2 && std::string_view(argv[1]) != "--bench")) return 2;
    boundaries();
    std::cout << "CUTREAD387 OK (518 scenarios)\n";
    if (argc == 2) {
        benchmark(true);
        benchmark(false);
    }
}
