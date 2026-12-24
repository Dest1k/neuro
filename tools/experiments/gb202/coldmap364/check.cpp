// SPDX-License-Identifier: MIT
// Cold fixture decomposition and validation. No clocks inside the collector.
#include "cost.hpp"
#include <cassert>
#include <limits>
#include <iostream>

using Values = std::array<std::int64_t, 6>;

static void rejected(const Cold364& c) {
    const Values sentinel{4,5,6,7,8,9};
    auto got = sentinel;
    assert(!c.finish(got) && got == sentinel);
}

int main() {
    Values out{};
    constexpr auto max = std::numeric_limits<std::int64_t>::max();
    for (auto base : {std::int64_t{0}, max - 100}) {
        Cold364 c{};
        for (unsigned i = 0; i != 6; ++i) {
            rejected(c);
            c.mark(i, base + i * 20);
            if (i == 1) {
                c.service(base+20, base+23);
                c.service(base+27, base+32);
                c.service(base+32, base+33);
            }
        }
        assert(c.finish(out) && (out == Values{20,11,9,20,20,20}));
        assert(c.finish(out) && (out == Values{20,11,9,20,20,20}));
        c.mark(6, base+100);
        rejected(c);
    }
    for (unsigned scenario = 0; scenario < 8; ++scenario) {
        Cold364 c{};
        c.mark(0, scenario == 0 ? -1 : 0);
        if (scenario == 1) c.service(1, 2);
        if (scenario == 2) c.mark(5, 1);
        c.mark(1, 10);
        if (scenario == 3) c.service(8, 11);
        if (scenario == 4) c.service(14, 11);
        if (scenario == 5) { c.service(10, 14); c.service(13, 16); }
        if (scenario == 6) c.service(12, 21);
        if (scenario == 7) c.mark(1, 10);
        for (unsigned i = 2; i < 6; ++i) c.mark(i, i*10);
        rejected(c);
    }
    Cold364 c{};
    for (unsigned i = 0; i < 6; ++i) c.mark(i, i);
    assert(c.finish(out) && (out == Values{1,1,0,1,1,1}));
    c.service(5, 5);
    rejected(c);
    // Exact boundaries, zero durations, full int64 range and adjacent calls.
    Cold364 wide{};
    wide.mark(0, 0);
    wide.mark(1, 0);
    wide.service(0, 0);
    wide.service(0, max);
    wide.service(max, max);
    for (unsigned i = 2; i < 6; ++i) wide.mark(i, max);
    assert(wide.finish(out) && (out == Values{0,0,max,0,0,0}));
    // Compare the collector against a separate union of occupied time slots.
    // 0xff schedules eight adjacent services, 0 none.
    for (unsigned mask = 0; mask < 256; ++mask) {
        Cold364 flow{};
        flow.mark(0, 0);
        flow.mark(1, 2);
        int occupied = 0;
        for (int bit = 0; bit < 8; ++bit) {
            if (mask & (1u << bit)) {
                flow.service(2 + bit, 3 + bit);
                ++occupied;
            }
        }
        for (unsigned stage = 2; stage < 6; ++stage) flow.mark(stage, 8 + stage);
        assert(flow.finish(out) && (out == Values{2,8-occupied,occupied,1,1,1}));
    }
    for (unsigned stage = 1; stage < 6; ++stage) {
        Cold364 backwards{};
        for (unsigned i = 0; i < 6; ++i)
            backwards.mark(i, i == stage ? 0 : 1);
        rejected(backwards);
    }
    std::cout << "Cold decomposition passed\n";
}
