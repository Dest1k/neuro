// SPDX-License-Identifier: MIT
#pragma once

#include <array>
#include <cstdint>
#include <string>

namespace stamps168 {

// observations counts accepted (monotonic) observations. rejected counts
// observations with at least one decreasing adjacent timestamp; rejected
// observations do not change sums or max_full_ns.
//
// sum_ns holds [t1 - t0, t2 - t1, t3 - t2] sums of adjacent host-time intervals.
// A saturating sum sets its bit in sum_overflow_mask:
// bit 0 = sum_ns[0], bit 1 = sum_ns[1], bit 2 = sum_ns[2].
struct GroupTotals {
    std::uint64_t observations = 0;
    std::uint64_t rejected = 0;
    std::array<std::uint64_t, 3> sum_ns{};
    std::uint32_t sum_overflow_mask = 0;
    std::uint64_t max_full_ns = 0;
};

struct Totals {
    GroupTotals new_staging;
    GroupTotals existing_staging;
};

// One consumer, only before the writer starts or after it joins.
// Neither concurrent readers nor multiple writers are supported.
Totals read() noexcept;
Totals take() noexcept;  // read and reset
void reset() noexcept;

bool merge(Totals& dst, const Totals& src) noexcept;
std::string report(const Totals& totals);

}  // namespace stamps168
