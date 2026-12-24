// SPDX-License-Identifier: MIT
// Synthetic single-thread CPU comparison. No worker or GPU control.
#include "discard399.hpp"
#include "cut387.hpp"
#include <algorithm>
#include <array>
#include <chrono>
#include <cstdint>
#include <cstdlib>
#include <iostream>
#include <string_view>

using Count = std::size_t;
#define CHECK(x) do { if (!(x)) { std::cerr << "Failure at " << __LINE__ << '\n'; std::abort(); } } while (false)

enum class Stop { never, before, fetching, consuming };

static void test(Count budget, Count available, Stop when, Count at,
                 Count reads, Count accepted, Count dropped) {
    std::atomic<bool> revoked{when == Stop::before};
    Count calls = 0, used = 0;
    auto next = [&]() noexcept {
        CHECK(calls == used && calls < reads);
        if (++calls == at && when == Stop::fetching) revoked.store(true, std::memory_order_release);
        return calls <= available;
    };
    auto consume = [&]() noexcept {
        CHECK(calls == used + 1 && used < accepted);
        if (++used == at && when == Stop::consuming) revoked.store(true, std::memory_order_release);
    };
    static_assert(noexcept(discard399(revoked, budget, next, consume)));
    auto counts = discard399(revoked, budget, next, consume);
    CHECK(counts.consumed == accepted && used == accepted && counts.discarded == dropped);
    CHECK(calls == reads && counts.consumed + counts.discarded == std::min(calls, available));
}

constexpr Count n = 131072;
template<bool track>
static double batch(bool empty) {
    std::atomic<bool> revoked{false};
    volatile bool ready = !empty;
    std::uint64_t sum = 0;
    Count used = 0, seen = 0, dropped = 0;
    auto next = [&]() noexcept { return ready; };
    auto consume = [&]() noexcept { sum += ++used; };
    using Clock = std::chrono::steady_clock;
    auto start = Clock::now();
    for (Count i = 0; i < (empty ? n : 1); ++i) {
        if constexpr (track) {
            auto result = discard399(revoked, n, next, consume);
            seen += result.consumed;
            dropped += result.discarded;
        } else {
            seen += cut387(revoked, n, next, consume);
        }
    }
    volatile std::uint64_t sink = sum + seen + dropped;
    auto elapsed = std::chrono::duration<double, std::nano>(Clock::now() - start);
    CHECK(seen == used && used == (empty ? 0 : n) && dropped == 0);
    CHECK(sink == std::uint64_t(used) * (used + 1) / 2 + used);
    return elapsed.count() / n;
}

static void bench(bool empty) {
    std::array<double, 31> a{}, b{};
    for (Count i = 0; i < a.size(); ++i) {
        if (i % 2) { b[i] = batch<true>(empty); a[i] = batch<false>(empty); }
        else { a[i] = batch<false>(empty); b[i] = batch<true>(empty); }
    }
    std::sort(a.begin(), a.end());
    std::sort(b.begin(), b.end());
    std::cout << (empty ? "empty ns/call" : "full ns/record")
              << " median 31 x " << n << " cut387 " << a[15] << " discard399 " << b[15] << '\n';
}

int main(int argc, char** argv) {
    if (argc > 2 || (argc == 2 && std::string_view(argv[1]) != "--bench")) return 2;
    test(0, 1, Stop::never, 0, 0, 0, 0);
    test(SIZE_MAX, 1, Stop::before, 0, 0, 0, 0);
    test(SIZE_MAX, 0, Stop::never, 0, 1, 0, 0);
    test(SIZE_MAX, 3, Stop::never, 0, 4, 3, 0);
    test(SIZE_MAX, 3, Stop::fetching, 4, 4, 3, 0); // No record on a failed next.
    test(1, 2, Stop::never, 0, 1, 1, 0);
    test(n, n, Stop::never, 0, n, n, 0);
    for (Count i = 1; i <= 256; ++i) {
        test(256, 256, Stop::fetching, i, i, i - 1, 1);
        test(256, 256, Stop::consuming, i, i, i, 0);
    }
    std::cout << "DISCARD399 OK (519 scenarios)\n";
    if (argc == 2) { bench(true); bench(false); }
}
