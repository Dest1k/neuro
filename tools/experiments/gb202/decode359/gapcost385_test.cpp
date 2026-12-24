// SPDX-License-Identifier: MIT
// One sequential owner, synthetic inputs only. No executor or service access.
#include "gap385.hpp"

#include <algorithm>
#include <chrono>
#include <cstdlib>
#include <iostream>
#include <limits>
#include <random>
#include <string_view>
#include <vector>

using I = std::int64_t;
using View = std::array<I, 5>;
constexpr I hi = std::numeric_limits<I>::max();
constexpr I lo = std::numeric_limits<I>::min();

static void check(bool ok, int line) {
    if (!ok) {
        std::cerr << "GAPCOST385 failed at line " << line << '\n';
        std::abort();
    }
}
#define CHECK(expr) check((expr), __LINE__)

static void unreadable(const Gap385& g, I now) {
    const View sentinel{lo, -1, 0, 5, hi};
    auto out = sentinel;
    CHECK(!g.read(now, out) && out == sentinel);
}

static void boundaries() {
    Gap385 g;
    View out{};
    static_assert(noexcept(g.push(1, 1, 1)) && noexcept(g.read(1, out)) && noexcept(g.close()));
    unreadable(g, hi);
    CHECK(g.push(1, 2, 1));
    for (I t : {lo, I{0}, I{1}}) unreadable(g, t);
    CHECK(g.read(2, out) && out == (View{1, 1, 0, 2, 1}));
    CHECK(g.push(1, 2, 3) && g.push(hi, hi, hi));
    unreadable(g, hi - 1);
    CHECK(g.read(hi, out) && out == (View{1, hi, hi - 1, hi, hi}));
    CHECK(!g.push(hi, hi, hi));
    unreadable(g, hi);
    for (bool started : {false, true}) {
        Gap385 revoked;
        if (started) CHECK(revoked.push(1, 1, 1));
        revoked.close();
        revoked.close();
        CHECK(!revoked.push(2, 2, 2));
        unreadable(revoked, hi);
    }
    auto reject = [](I stamp, I received, I count, bool started = false) {
        Gap385 x;
        if (started) CHECK(x.push(3, 5, 7));
        CHECK(!x.push(stamp, received, count));
        unreadable(x, hi);
        CHECK(!x.push(8, 9, 10));
        unreadable(x, hi);
    };
    for (I bad : {lo, I{-1}, I{0}}) {
        reject(bad, 2, 1);
        reject(1, bad, 1);
        reject(1, 2, bad);
    }
    reject(4, 3, 1);
    reject(2, 6, 8, true);
    reject(4, 4, 8, true);
    reject(4, 6, 7, true);
    reject(4, 6, 6, true);
}

struct Event { I stamp, received, count, now; };

static std::vector<Event> series(std::size_t n, unsigned seed) {
    std::mt19937 rng(seed);
    std::vector<Event> events(n);
    I t = 1, r = 1, count = 0;
    for (auto& e : events) {
        t += rng() % 64;
        r = std::max(r, t + static_cast<I>(rng() % 128));
        count += 1 + rng() % 6;
        e = {t, r, count, r + static_cast<I>(rng() % 8)};
    }
    return events;
}

static void compare() {
    const auto events = series(1U << 20, 385);
    Gap385 g;
    std::size_t n = 0;
    for (const auto& e : events) {
        CHECK(g.push(e.stamp, e.received, e.count));
        ++n;
        if (n > 256 && (n & (n - 1))) continue;
        I worst = 0;
        for (std::size_t i = 1; i < n; ++i)
            worst = std::max(worst, events[i].stamp - events[i - 1].stamp);
        unreadable(g, e.received - 1);
        View out{};
        CHECK(g.read(e.now, out));
        CHECK(out == (View{events.front().stamp, e.stamp, worst, e.received, e.count}));
    }
}

static void benchmark() {
    // Different inputs per batch. Consume all five fields and commit the
    // checksum before the second clock read. Includes checks and summation.
    using Clock = std::chrono::steady_clock;
    std::array<double, 31> samples{};
    std::uint64_t checksum = 0;
    for (unsigned round = 0; round <= samples.size(); ++round) {
        const auto events = series(65536, 1000 + round);
        Gap385 g;
        View out{};
        std::uint64_t sum = 0;
        const auto begin = Clock::now();
        for (const auto& e : events) {
            CHECK(g.push(e.stamp, e.received, e.count) && g.read(e.now, out));
            for (auto v : out) sum += static_cast<std::uint64_t>(v);
        }
        volatile std::uint64_t sink = sum;
        const auto elapsed = std::chrono::duration<double, std::nano>(Clock::now() - begin);
        checksum ^= sink;
        if (round) samples[round - 1] = elapsed.count() / events.size();
    }
    std::sort(samples.begin(), samples.end());
    std::cout << "31 x 65536 push+read ns/event min " << samples.front()
              << " median " << samples[15] << " max " << samples.back()
              << " checksum " << checksum << '\n';
}

int main(int argc, char** argv) {
    if (argc > 2 || (argc == 2 && std::string_view(argv[1]) != "--bench")) return 2;
    boundaries();
    compare();
    std::cout << "GAPCOST385 OK (1048576 events)\n";
    if (argc == 2) benchmark();
}
