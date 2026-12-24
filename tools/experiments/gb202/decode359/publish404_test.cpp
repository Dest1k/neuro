// SPDX-License-Identifier: MIT
// One writer and a competing reader. Local CPU experiment only.
#include "publish404.hpp"
#include <cassert>
#include <chrono>
#include <cstdlib>
#include <future>
#include <iostream>
#include <thread>

using Pair = std::pair<std::uint32_t, std::uint32_t>;

static void limits() {
    Counter404 c;
    static_assert(noexcept(c.publish(1, 2)) && noexcept(c.read()));
    assert(c.read() == Pair(0, 0));
    assert(c.publish(1, 2));
    assert(!c.publish(SIZE_MAX, 0) && !c.publish(0, SIZE_MAX));
    assert(c.read() == Pair(1, 2));
    assert(c.publish(UINT32_MAX - 1, 0));
    assert(!c.publish(1, 1));
    assert(c.read() == Pair(UINT32_MAX, 2));
    assert(c.publish(0, UINT32_MAX - 2));
    assert(!c.publish(0, 1) && c.publish(0, 0));
    assert(c.read() == Pair(UINT32_MAX, UINT32_MAX));
}

template<bool rmw> static void benchmark() {
    constexpr std::uint32_t n = 1u << 20;
    Counter404 c;
    std::atomic<std::uint64_t> sum{0};
    std::promise<void> start;
    std::thread reader([&, ready = start.get_future()] {
        ready.wait();
        Pair prev{};
        for (std::uint32_t i = 0; i < n; ++i) {
            Pair v;
            if constexpr (rmw) {
                auto p = sum.load(std::memory_order_acquire);
                v = {std::uint32_t(p), std::uint32_t(p >> 32)};
            } else v = c.read();
            assert(v.first >= prev.first && v.first <= n && v.second == 2 * v.first);
            prev = v;
        }
    });
    using Clock = std::chrono::steady_clock;
    start.set_value();
    auto begin = Clock::now();
    for (std::uint32_t i = 0; i < n; ++i) {
        if constexpr (rmw) sum.fetch_add((2ull << 32) + 1, std::memory_order_release);
        else if (!c.publish(1, 2)) std::abort();
    }
    auto elapsed = Clock::now() - begin;
    reader.join();
    if constexpr (rmw) assert(sum.load() == ((2ull << 32) + 1) * n);
    else assert(c.read() == Pair(n, 2 * n));
    std::cout << (rmw ? "rmw" : "store") << " ns/batch "
              << std::chrono::duration<double, std::nano>(elapsed).count() / n << '\n';
}

int main() {
    limits();
    benchmark<true>();
    benchmark<false>();
}
