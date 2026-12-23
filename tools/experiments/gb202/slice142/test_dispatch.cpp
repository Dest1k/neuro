// SPDX-License-Identifier: MIT
#include "dispatch.hpp"
#include <algorithm>
#include <array>
#include <climits>
#include <iostream>

namespace {
using slice142::Batch;
using slice142::dispatch;

void require(bool ok) {
    if (!ok) throw std::logic_error("SLICE142 invariant");
}

// A blocked ready() reserves nothing. In contrast, an interrupted submit()
// consumes the entire reservation, even when it issued zero panels.
void exercise(unsigned first, unsigned width, unsigned cut, unsigned done, bool before) {
    unsigned cursor = first, calls = 0, checks = 0;
    std::array<unsigned,64> used{};
    bool paused = false;
    auto ready = [&] {
        require(!paused && cursor < 64 && checks == calls);
        ++checks;
        if (before && cursor == cut) paused = true;
        return !paused;
    };
    auto submit = [&](unsigned base, unsigned count) {
        require(!paused && base == cursor && checks == ++calls);
        require(count == std::min(width,64u - base));
        for (unsigned i = base; i < base + count; ++i) require(++used.at(i) == 1);
        cursor += count;
        paused = base == cut;
        return Batch{paused ? done : count, paused};
    };
    auto p = dispatch(first,width,ready,submit);
    const auto reserved = before ? 0u : std::min(width,64u - cut);
    require(p.held && p.next == cut + reserved && p.next == cursor);
    require(p.completed == cut - first + done && p.cancelled == reserved - done);
    require(checks == calls + static_cast<unsigned>(before));

    // A second hold before release cannot advance the reservation.
    auto same = dispatch(p.next,width,[]{return false;},submit);
    require(same.next == cursor && same.held == (cursor < 64));
    require(!same.completed && !same.cancelled);

    auto restart = dispatch(p.next,width,[]{return true;},[&](unsigned base,unsigned n) {
        require(base == cursor && n == std::min(width,64u - base));
        for (unsigned i = base; i < base+n; ++i) require(++used.at(i) == 1);
        cursor += n;
        return Batch{n,false};
    });
    require(!restart.held && restart.next == 64 && !restart.cancelled);
    require(first + p.completed + p.cancelled + restart.completed == 64);
    for (unsigned i = 0; i < 64; ++i) require(used[i] == static_cast<unsigned>(i >= first));
}

template<class E, class F> void rejects(F f) {
    try { f(); } catch (const E&) { return; }
    throw std::logic_error("invalid result was accepted");
}

void faults() {
    unsigned calls = 0;
    auto ready = [&]{ ++calls; return true; };
    auto submit = [&](unsigned, unsigned n){ ++calls; return Batch{n,false}; };
    for (auto width : {0u,3u,5u,15u,17u,UINT_MAX})
        rejects<std::invalid_argument>([&]{ dispatch(0,width,ready,submit); });
    for (auto start : {65u,UINT_MAX})
        rejects<std::invalid_argument>([&]{ dispatch(start,16,ready,submit); });
    auto end = dispatch(64,8,ready,submit);
    require(!calls && !end.held && end.next == 64 && !end.completed && !end.cancelled);
    for (Batch bad : {Batch{4,false},Batch{6,true},Batch{6,false}}) {
        calls = 0;
        rejects<std::runtime_error>([&]{
            dispatch(59,16,ready,[&](unsigned, unsigned){ ++calls; return bad; });
        });
        require(calls == 2);
    }
    struct Fault {};
    calls = 0;
    rejects<Fault>([&]{
        dispatch(0,8,[&]() -> bool { ++calls; throw Fault{}; },submit);
    });
    require(calls == 1);
    calls = 0;
    rejects<Fault>([&]{
        dispatch(0,8,ready,[&](unsigned,unsigned) -> Batch { ++calls; throw Fault{}; });
    });
    require(calls == 2);
}
} // namespace

int main() {
    faults();
    unsigned paths = 0;
    for (unsigned first = 0; first < 64; ++first)
        for (unsigned width : {1u,2u,4u,8u,16u})
            for (unsigned cut = first; cut < 64; cut += width) {
                exercise(first,width,cut,0,true);
                ++paths;
                for (unsigned done = 0; done <= std::min(width,64u-cut); ++done) {
                    exercise(first,width,cut,done,false);
                    ++paths;
                }
            }
    std::cout << "SLICE142 PASS " << paths << " pause/resume paths and fault cases\n";
}
