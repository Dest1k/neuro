// SPDX-License-Identifier: MIT
#pragma once
#include <chrono>
#include <cstdint>

// One compute thread writes the counters. The test reads them after join.
namespace width19 {
using Clock = std::chrono::steady_clock;
constexpr std::uint32_t limit = 513;
inline Clock::time_point begin, end;
inline unsigned finished = 0;
inline void before_claim() {
    if (!finished) begin = Clock::now();
}
inline void after_finish() {
    if (++finished == limit) end = Clock::now();
}
}
