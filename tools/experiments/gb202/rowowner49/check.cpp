// SPDX-License-Identifier: MIT
#include "../rowpend48/host_fixture.hpp"
#include <exception>
#include <type_traits>
namespace neuro::pearl {
#include "owner.inc"
}
using namespace rowuse;
static_assert(!std::is_copy_constructible_v<RowOwner> && !std::is_move_constructible_v<RowOwner>);
static_assert(!std::is_copy_constructible_v<RowOwner::Attempt>);
template<class T, class = void> struct can_arm : std::false_type {};
template<class T> struct can_arm<T, std::void_t<decltype(
    std::declval<RowOwner&>().arm(std::declval<T>(), 1, ticket))>> : std::true_type {};
static_assert(can_arm<const Request&>::value && !can_arm<Request&&>::value);

static unsigned fills, in_flight;
extern "C" int __real_pearl_fill_random_a_row(const uint8_t*, int, int, int, int8_t*, int*);
extern "C" int __wrap_pearl_fill_random_a_row(const uint8_t* s, int n, int m, int k,
                                              int8_t* a, int* row) {
    ++fills;
    if (pending) ++in_flight;
    return __real_pearl_fill_random_a_row(s, n, m, k, a, row);
}

namespace {
void finish() {
    h::suspend_compute();
    assert(!pending && !staging && frees == allocations);
    h::resume_compute();
}
void sequence() {
    auto r = initial(1);
    std::vector<PreparedInput> expected;
    for (r.attempt_index = 0; r.attempt_index < max_attempts; ++r.attempt_index)
        expected.push_back(prepare_zero_b(r));

    RowOwner owner;
    std::uint64_t stamp = 0;
    for (r.attempt_index = 0; r.attempt_index < max_attempts; ++r.attempt_index) {
        const auto i = r.attempt_index;
        const auto before = fills;
        // The caller has already selected this index. The owner never reserves one.
        const auto a = owner.prepare_next(r, {}, ticket);
        const auto& ref = expected[i];
        if (!i) stamp = a.signal_stamp;
        assert(stamp && a.signal_stamp == stamp && a.signal_attempt == i);
        assert(a.changed_row == ref.changed_row && a.mutation_rows == ref.mutation_rows &&
               a.signal_a == ref.signal_a && a.signal_bt == ref.signal_bt &&
               a.job_key == ref.job_key && a.row_seed == ref.row_seed &&
               a.commitment_a == ref.commitment_a && a.commitment_b == ref.commitment_b &&
               a.a_noise_seed == ref.a_noise_seed && a.b_noise_seed == ref.b_noise_seed);
        assert(fills == before + (i == 0));
        auto guard = owner.arm(r, stamp, ticket);
        const auto calls = fills;
        const auto y = h::detail::compute_pending_winner(
            panel(a), 0, nullptr, nullptr, RowOwner::pending, &owner);
        assert(!pending && y.jackpot_evaluated && !y.jackpot_hit);
        RowOwner::pending(&owner);  // Duplicate callback cannot generate a second row.
        assert(fills == calls + (i + 1 < max_attempts));
        guard.keep_miss(ticket, !h::compute_suspended());
    }
    assert(in_flight == max_attempts - 1);
    finish();
}

enum class Mode { moved, superseded, hit, copy_error, sync_error, revoked, reset, discard,
                  unwind, no_result, no_callback, old_stamp, old_generation, changed,
                  zero, bad_request, cancelled };
void exercise(Mode mode) {
    RowOwner owner;
    auto r = initial(10 + static_cast<int>(mode));
    auto a = prepare_zero_b(r);
    const auto stamp = a.signal_stamp;
    result = mode == Mode::hit ? f::tile_count(shape) - 1 : miss;
    fail_copy = mode == Mode::copy_error;
    fail_sync = mode == Mode::sync_error;
    bool threw = false;
    try {
        auto first = owner.arm(r, stamp + (mode == Mode::old_stamp), ticket);
        auto guard = std::move(first);
        const auto y = h::detail::compute_pending_winner(panel(a), 0, nullptr, nullptr,
            mode == Mode::no_callback ? nullptr : RowOwner::pending, &owner);
        assert(y.jackpot_evaluated && y.jackpot_hit == (mode == Mode::hit));
        if (mode == Mode::superseded) {
            auto next = owner.arm(r, stamp, ticket);
            RowOwner::pending(&owner);
            next.keep_miss(ticket, true);
            guard.discard();
        } else if (!y.jackpot_hit && mode != Mode::no_result) {
            guard.keep_miss(ticket + (mode == Mode::old_generation), mode != Mode::revoked);
            first.discard();
            if (mode == Mode::unwind) throw std::runtime_error("after confirmation");
            if (mode == Mode::discard) guard.discard();
        }
    } catch (const std::runtime_error&) { threw = true; }
    assert(threw == (mode == Mode::copy_error || mode == Mode::sync_error || mode == Mode::unwind));
    assert(!pending && !fail_copy && !fail_sync);
    if (mode == Mode::reset) owner.reset();
    ++r.attempt_index;
    if (mode == Mode::bad_request) {
        auto invalid = r;
        invalid.header.clear();
        try { owner.prepare_next(invalid, {}, ticket); std::abort(); }
        catch (const std::invalid_argument&) {}
    }
    if (mode == Mode::cancelled) {
        try {
            owner.prepare_next(r, [] { throw std::runtime_error("cancelled"); }, ticket);
            std::abort();
        } catch (const std::runtime_error&) {}
    }
    const auto before = fills;
    const auto gen = mode == Mode::zero ? 0 : ticket + (mode == Mode::changed);
    const auto b = owner.prepare_next(r, {}, gen);
    const bool consumed = mode == Mode::moved || mode == Mode::superseded;
    assert(b.signal_attempt == 1 && fills == before + !consumed);
    const auto after = fills;
    ++r.attempt_index;
    assert(owner.prepare_next(r, {}, ticket).signal_attempt == 2 && fills == after + 1);
    finish();
}
}
int main() {
    expect_slot = true;
    sequence();
    for (auto mode : {Mode::moved, Mode::superseded, Mode::hit, Mode::copy_error,
                      Mode::sync_error, Mode::revoked, Mode::reset, Mode::discard,
                      Mode::unwind, Mode::no_result, Mode::no_callback, Mode::old_stamp,
                      Mode::old_generation, Mode::changed, Mode::zero, Mode::bad_request,
                      Mode::cancelled})
        exercise(mode);
    std::puts("PASS 64 indices, 63 in-flight forecasts, 17 lifetime cases (simulated CUDA)");
}
