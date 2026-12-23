// SPDX-License-Identifier: MIT
// Standalone C++17 accumulator for neuro_trace_first_panel.

#include <array>
#include <cstdint>
#include <limits>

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

}  // namespace stamps168

namespace {

stamps168::Totals stamps_state;

void add_sum(std::uint64_t& sum, std::uint32_t& mask, unsigned bit,
             std::uint64_t value) noexcept {
    constexpr auto max = std::numeric_limits<std::uint64_t>::max();
    if (sum > max - value) {
        sum = max;
        mask |= (std::uint32_t{1} << bit);
    } else {
        sum += value;
    }
}

}  // namespace

extern "C" void neuro_trace_first_panel(
    std::uint64_t after_next_ns,
    std::uint64_t after_resident_ns,
    std::uint64_t after_staging_ns,
    std::uint64_t after_enqueue_ns,
    bool new_staging) noexcept {
    // TRACE165 already holds the cache lock. One writer per process.
    auto& group = new_staging ? stamps_state.new_staging : stamps_state.existing_staging;
    if (after_resident_ns < after_next_ns || after_staging_ns < after_resident_ns ||
        after_enqueue_ns < after_staging_ns) {
        ++group.rejected;
        return;
    }

    ++group.observations;
    add_sum(group.sum_ns[0], group.sum_overflow_mask, 0, after_resident_ns - after_next_ns);
    add_sum(group.sum_ns[1], group.sum_overflow_mask, 1, after_staging_ns - after_resident_ns);
    add_sum(group.sum_ns[2], group.sum_overflow_mask, 2, after_enqueue_ns - after_staging_ns);
    const auto full = after_enqueue_ns - after_next_ns;
    if (full > group.max_full_ns) group.max_full_ns = full;
}

namespace stamps168 {

Totals read() noexcept {
    return stamps_state;
}

Totals take() noexcept {
    const auto out = stamps_state;
    stamps_state = Totals{};
    return out;
}

void reset() noexcept {
    stamps_state = Totals{};
}

}  // namespace stamps168

#if defined(STAMPS168_TEST)

#include <iostream>
#include <thread>

namespace {

bool same_group(const stamps168::GroupTotals& left, const stamps168::GroupTotals& right) {
    return left.observations == right.observations && left.rejected == right.rejected &&
           left.sum_ns == right.sum_ns && left.sum_overflow_mask == right.sum_overflow_mask &&
           left.max_full_ns == right.max_full_ns;
}

bool same_totals(const stamps168::Totals& left, const stamps168::Totals& right) {
    return same_group(left.new_staging, right.new_staging) &&
           same_group(left.existing_staging, right.existing_staging);
}

bool zero_totals(const stamps168::Totals& value) {
    return same_totals(value, stamps168::Totals{});
}

bool check(bool ok, const char* message) {
    if (!ok) std::cerr << "STAMPS168_TEST: " << message << '\n';
    return ok;
}

}  // namespace

int main() {
    stamps168::reset();
    constexpr auto max = std::numeric_limits<std::uint64_t>::max();

    std::thread writer([] {
        // New staging: two normal records, a zero-length record, two rejected
        // records, then enough large intervals to overflow all three sums.
        neuro_trace_first_panel(100, 120, 150, 200, true);
        neuro_trace_first_panel(200, 220, 250, 300, true);
        neuro_trace_first_panel(1000, 1000, 1000, 1000, true);
        neuro_trace_first_panel(500, 499, 499, 499, true);    // t1 < t0
        neuro_trace_first_panel(600, 600, 600, 599, true);    // t3 < t2
        neuro_trace_first_panel(0, max, max, max, true);
        neuro_trace_first_panel(0, 0, max, max, true);
        neuro_trace_first_panel(0, 0, 0, max, true);

        // Existing staging: normal/zero/rejected records that stay exact.
        neuro_trace_first_panel(1000, 1010, 1030, 1060, false);
        neuro_trace_first_panel(2000, 2020, 2050, 2090, false);
        neuro_trace_first_panel(3000, 3000, 3000, 3000, false);
        neuro_trace_first_panel(4000, 4000, 3999, 3999, false);  // t2 < t1
    });
    writer.join();

    const auto first = stamps168::read();
    bool ok = true;
    ok = check(first.new_staging.observations == 6, "new observations") && ok;
    ok = check(first.new_staging.rejected == 2, "new rejected") && ok;
    ok = check(first.new_staging.sum_ns[0] == max &&
               first.new_staging.sum_ns[1] == max &&
               first.new_staging.sum_ns[2] == max,
               "new saturated sums") && ok;
    ok = check(first.new_staging.sum_overflow_mask == 0x7u, "new overflow mask") && ok;
    ok = check(first.new_staging.max_full_ns == max, "new maximum") && ok;

    ok = check(first.existing_staging.observations == 3, "existing observations") && ok;
    ok = check(first.existing_staging.rejected == 1, "existing rejected") && ok;
    ok = check(first.existing_staging.sum_ns[0] == 30 &&
               first.existing_staging.sum_ns[1] == 50 &&
               first.existing_staging.sum_ns[2] == 70,
               "existing adjacent sums") && ok;
    ok = check(first.existing_staging.sum_overflow_mask == 0, "existing overflow mask") && ok;
    ok = check(first.existing_staging.max_full_ns == 90, "existing maximum") && ok;

    const auto second = stamps168::read();
    ok = check(same_totals(first, second), "read must not reset") && ok;
    const auto taken = stamps168::take();
    ok = check(same_totals(first, taken), "take returned wrong totals") && ok;
    ok = check(zero_totals(stamps168::read()), "take must reset") && ok;
    neuro_trace_first_panel(0, max, max, max, true);
    const auto exact = stamps168::read().new_staging;
    ok = check(exact.sum_ns[0] == max && exact.sum_overflow_mask == 0,
               "exact maximum must not count as overflow") && ok;
    stamps168::reset();
    ok = check(zero_totals(stamps168::read()), "reset must clear") && ok;
    if (!ok) return 1;
    return 0;
}

#endif
