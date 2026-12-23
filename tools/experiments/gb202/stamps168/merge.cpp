// SPDX-License-Identifier: MIT
// Merge two stamps168 snapshots without touching the module's global state.

#include "stamps.hpp"

#include <limits>

namespace {

constexpr std::uint32_t valid_overflow_mask = 0x7u;

bool merge_group(stamps168::GroupTotals& dst, const stamps168::GroupTotals& src) noexcept {
    if ((dst.sum_overflow_mask & ~valid_overflow_mask) != 0 ||
        (src.sum_overflow_mask & ~valid_overflow_mask) != 0)
        return false;

    constexpr auto max = std::numeric_limits<std::uint64_t>::max();
    if (dst.observations > max - src.observations ||
        dst.rejected > max - src.rejected)
        return false;

    dst.sum_overflow_mask |= src.sum_overflow_mask;
    for (std::size_t i = 0; i < dst.sum_ns.size(); ++i) {
        if (dst.sum_ns[i] > max - src.sum_ns[i]) {
            dst.sum_ns[i] = max;
            dst.sum_overflow_mask |= (std::uint32_t{1} << i);
        } else {
            dst.sum_ns[i] += src.sum_ns[i];
        }
    }
    dst.observations += src.observations;
    dst.rejected += src.rejected;
    if (src.max_full_ns > dst.max_full_ns) dst.max_full_ns = src.max_full_ns;
    return true;
}

}  // namespace

namespace stamps168 {

bool merge(Totals& dst, const Totals& src) noexcept {
    if (&dst == &src) return false;

    Totals candidate = dst;
    if (!merge_group(candidate.new_staging, src.new_staging)) return false;
    if (!merge_group(candidate.existing_staging, src.existing_staging)) return false;
    dst = candidate;
    return true;
}

}  // namespace stamps168

#if defined(MERGE174_TEST)

#include <iostream>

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

bool check(bool ok, const char* message) {
    if (!ok) std::cerr << "MERGE174_TEST: " << message << '\n';
    return ok;
}

}  // namespace

int main() {
    constexpr auto max = std::numeric_limits<std::uint64_t>::max();
    bool ok = true;

    // Groups with different accumulated sizes, including a max from each side.
    stamps168::Totals dst;
    dst.new_staging.observations = 2;
    dst.new_staging.rejected = 1;
    dst.new_staging.sum_ns = {10, 20, 30};
    dst.new_staging.max_full_ns = 100;
    dst.existing_staging.observations = 5;
    dst.existing_staging.rejected = 4;
    dst.existing_staging.sum_ns = {50, 60, 70};
    dst.existing_staging.max_full_ns = 900;

    stamps168::Totals src;
    src.new_staging.observations = 3;
    src.new_staging.rejected = 2;
    src.new_staging.sum_ns = {1, 2, 3};
    src.new_staging.max_full_ns = 150;
    src.existing_staging.observations = 7;
    src.existing_staging.rejected = 6;
    src.existing_staging.sum_ns = {5, 6, 7};
    src.existing_staging.max_full_ns = 700;

    stamps168::Totals expected;
    expected.new_staging.observations = 5;
    expected.new_staging.rejected = 3;
    expected.new_staging.sum_ns = {11, 22, 33};
    expected.new_staging.max_full_ns = 150;
    expected.existing_staging.observations = 12;
    expected.existing_staging.rejected = 10;
    expected.existing_staging.sum_ns = {55, 66, 77};
    expected.existing_staging.max_full_ns = 900;

    const bool normal_ok = stamps168::merge(dst, src);
    ok = check(normal_ok && same_totals(dst, expected), "different group sizes") && ok;

    // Empty destination and empty source.
    stamps168::Totals payload;
    payload.new_staging.observations = 1;
    payload.new_staging.rejected = 2;
    payload.new_staging.sum_ns = {1, 2, 3};
    payload.new_staging.max_full_ns = 4;
    payload.existing_staging.observations = 2;
    payload.existing_staging.rejected = 3;
    payload.existing_staging.sum_ns = {4, 5, 6};
    payload.existing_staging.max_full_ns = 7;

    stamps168::Totals into_empty;
    const bool empty_ok = stamps168::merge(into_empty, payload);
    ok = check(empty_ok && same_totals(into_empty, payload), "empty destination") && ok;

    stamps168::Totals keep = payload;
    const stamps168::Totals empty{};
    const bool zero_ok = stamps168::merge(keep, empty);
    ok = check(zero_ok && same_totals(keep, payload), "empty source") && ok;

    // Counters and sums reach exactly UINT64_MAX without being called overflow.
    stamps168::Totals exact_dst;
    exact_dst.new_staging.observations = max - 10;
    exact_dst.new_staging.rejected = max - 20;
    exact_dst.new_staging.sum_ns = {max - 10, max - 20, max - 30};
    exact_dst.new_staging.max_full_ns = max - 1;

    stamps168::Totals exact_src;
    exact_src.new_staging.observations = 10;
    exact_src.new_staging.rejected = 20;
    exact_src.new_staging.sum_ns = {10, 20, 30};
    exact_src.new_staging.max_full_ns = max;

    stamps168::Totals exact_expected;
    exact_expected.new_staging.observations = max;
    exact_expected.new_staging.rejected = max;
    exact_expected.new_staging.sum_ns = {max, max, max};
    exact_expected.new_staging.max_full_ns = max;

    const bool exact_ok = stamps168::merge(exact_dst, exact_src);
    ok = check(exact_ok && same_totals(exact_dst, exact_expected), "exact limits") && ok;

    // Preserve both masks and set a new bit when a third sum overflows.
    stamps168::Totals sat_dst;
    sat_dst.new_staging.observations = 2;
    sat_dst.new_staging.rejected = 1;
    sat_dst.new_staging.sum_ns = {max, max - 10, 0};
    sat_dst.new_staging.sum_overflow_mask = 0x1u;
    sat_dst.new_staging.max_full_ns = 100;

    stamps168::Totals sat_src;
    sat_src.new_staging.observations = 3;
    sat_src.new_staging.rejected = 4;
    sat_src.new_staging.sum_ns = {0, 20, max};
    sat_src.new_staging.sum_overflow_mask = 0x4u;
    sat_src.new_staging.max_full_ns = 200;

    stamps168::Totals sat_expected;
    sat_expected.new_staging.observations = 5;
    sat_expected.new_staging.rejected = 5;
    sat_expected.new_staging.sum_ns = {max, max, max};
    sat_expected.new_staging.sum_overflow_mask = 0x7u;
    sat_expected.new_staging.max_full_ns = 200;

    const bool sat_ok = stamps168::merge(sat_dst, sat_src);
    ok = check(sat_ok && same_totals(sat_dst, sat_expected), "saturation and masks") && ok;

    // A failure in the second group must not leave the first group merged.
    stamps168::Totals invalid_dst;
    invalid_dst.new_staging.observations = 1;
    invalid_dst.new_staging.sum_ns = {1, 2, 3};
    invalid_dst.existing_staging.observations = 2;
    invalid_dst.existing_staging.sum_ns = {4, 5, 6};
    invalid_dst.existing_staging.max_full_ns = 7;

    stamps168::Totals invalid_src;
    invalid_src.new_staging.observations = 3;
    invalid_src.new_staging.sum_ns = {4, 5, 6};
    invalid_src.existing_staging.sum_overflow_mask = 0x8u;

    const stamps168::Totals invalid_before = invalid_dst;
    const bool invalid_ok = stamps168::merge(invalid_dst, invalid_src);
    ok = check(!invalid_ok && same_totals(invalid_dst, invalid_before),
               "invalid mask in second group must roll back") && ok;

    // Invalid destination mask is rejected as well.
    stamps168::Totals bad_dst;
    bad_dst.new_staging.sum_overflow_mask = 0x8u;
    const stamps168::Totals bad_dst_before = bad_dst;
    const bool bad_dst_ok = stamps168::merge(bad_dst, payload);
    ok = check(!bad_dst_ok && same_totals(bad_dst, bad_dst_before),
               "invalid destination mask") && ok;

    // Observations overflow is a failure, not saturation.
    stamps168::Totals obs_dst;
    obs_dst.new_staging.observations = max;
    obs_dst.new_staging.max_full_ns = 8;
    stamps168::Totals obs_src;
    obs_src.new_staging.observations = 1;
    obs_src.new_staging.max_full_ns = 16;
    const stamps168::Totals obs_before = obs_dst;
    const bool obs_ok = stamps168::merge(obs_dst, obs_src);
    ok = check(!obs_ok && same_totals(obs_dst, obs_before), "observations overflow") && ok;

    // Rejected overflow in the second group also rolls back the first.
    stamps168::Totals rejected_dst;
    rejected_dst.new_staging.observations = 1;
    rejected_dst.existing_staging.rejected = max;
    rejected_dst.existing_staging.max_full_ns = 8;
    stamps168::Totals rejected_src;
    rejected_src.new_staging.observations = 2;
    rejected_src.existing_staging.rejected = 1;
    rejected_src.existing_staging.max_full_ns = 16;
    const stamps168::Totals rejected_before = rejected_dst;
    const bool rejected_ok = stamps168::merge(rejected_dst, rejected_src);
    ok = check(!rejected_ok && same_totals(rejected_dst, rejected_before),
               "rejected overflow in second group must roll back") && ok;

    // Same object aliasing is rejected without changing it.
    stamps168::Totals aliased;
    aliased.new_staging.observations = 4;
    aliased.existing_staging.rejected = 5;
    const stamps168::Totals aliased_before = aliased;
    const bool alias_ok = stamps168::merge(aliased, aliased);
    ok = check(!alias_ok && same_totals(aliased, aliased_before),
               "same object must be rejected") && ok;

    if (!ok) return 1;
    return 0;
}

#endif
