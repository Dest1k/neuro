// SPDX-License-Identifier: MIT
#include "neuro/fullk.hpp"
#include "neuro/pearl_input.hpp"
#include "fixtures/pearl_golden.hpp"
#include "cp_noise.h"

#include <algorithm>
#include <cstddef>
#include <cstdint>
#include <iostream>
#include <stdexcept>
#include <vector>

namespace {
namespace fullk = neuro::fullk;
namespace pearl = neuro::pearl;
using Matrix = std::vector<std::int8_t>;
using Input = pearl::PreparedInput;
constexpr fullk::Shape baseline{1536, 5120};
constexpr fullk::Shape geo1{1536, 6016};
constexpr int k = fullk::inner;

void require(bool condition, const char* message) {
    if (!condition) throw std::runtime_error(message);
}

template<class F>
void expect_invalid(F&& action, const char* message) {
    try {
        action();
    } catch (const std::invalid_argument&) {
        return;
    }
    throw std::runtime_error(message);
}

// Single-threaded: the donor selectors are process-global. Rebuild both
// operands from the request, without reading either process cache.
fullk::Input dense_reference(const pearl::Request& req, const Input& actual) {
    const auto [m, n] = req.shape;
    Matrix signal(std::size_t(m) * k), zero_bt(std::size_t(n) * k);
    std::vector<int> mutations;
    for (std::uint32_t i = 0; i <= req.attempt_index; ++i) {
        const auto seed = pearl::derive_row_seed(req.seed, i);
        int row = -1;
        require(pearl_fill_random_a_row(seed.data(), pearl::attempt_seed_bytes, m, k,
                                        signal.data(), &row) == 0, "cannot rebuild A");
        mutations.push_back(row);
    }
    require(mutations == actual.mutation_rows && signal == actual.signal_a,
            "signal A or mutation prefix differs from replay");

    pearl_set_cutlass_fused(0);
    pearl_set_contiguous_tiles(1);
    pearl_set_contiguous_tile_shape(fullk::hash_rows, fullk::hash_cols);
    pearl::Digest key{}, root_a{}, root_b{}, seed_a{}, seed_b{};
    pearl_job_key(req.header.data(), pearl::header_bytes, key.data());
    pearl_keyed_digest_int8(signal.data(), signal.size(), key.data(), root_a.data());
    pearl_keyed_digest_int8(zero_bt.data(), zero_bt.size(), key.data(), root_b.data());
    require(key == actual.job_key && root_a == actual.commitment_a && root_b == actual.commitment_b,
            "cached commitment differs from a full digest");
    pearl_derive_noise_seeds(key.data(), root_a.data(), root_b.data(), m, n, 1,
                             seed_b.data(), seed_a.data());
    require(seed_a == actual.a_noise_seed && seed_b == actual.b_noise_seed,
            "noise seeds differ from the v3 reference");

    fullk::Input dense;
    dense.shape = req.shape;
    dense.a.resize(signal.size());
    dense.bt.resize(zero_bt.size());
    require(pearl_build_noisy_matrices(m, n, k, fullk::rank, seed_b.data(), seed_a.data(),
                                        signal.data(), zero_bt.data(), dense.a.data(), dense.bt.data()) == 0,
            "cannot build dense donor matrices");
    return dense;
}

fullk::Input last_panel(Input& input) {
    const auto [m, n] = input.noisy.shape;
    return pearl::materialize_proof_panel(input, m - fullk::hash_rows, n - fullk::hash_cols);
}

Input observe(const pearl::Request& req) {
    auto input = pearl::prepare_zero_b(req);
    require(input.noisy.shape.rows == req.shape.rows && input.noisy.shape.cols == req.shape.cols &&
            input.signal_attempt == req.attempt_index, "prepared shape or index mismatch");
    Matrix signal, bt;
    pearl::copy_cached_signal(input.signal_stamp, req.attempt_index, signal);
    pearl::copy_cached_noisy_bt(input.noisy.bt_resident_stamp, bt);
    auto fused = input;
    pearl::fuse_noisy_a(fused);
    const auto panel = last_panel(input);
    require(input.signal_a == signal, "materialized A differs from current cache");
    const auto dense = dense_reference(req, input);
    require(bt == dense.bt, "cached Bt differs from fresh donor bytes");
    require(fused.noisy.a == dense.a && fused.noisy.bt == dense.bt,
            "full materialization differs from fresh donor bytes");

    // The last 8x16 tile occupies the lower half of the 16x16 panel.
    constexpr auto bytes = std::size_t(16) * k;
    fullk::Input expected;
    expected.shape = {16, 16};
    expected.a.assign(dense.a.end() - bytes, dense.a.end());
    expected.bt.assign(dense.bt.end() - bytes, dense.bt.end());
    require(panel.shape.rows == 16 && panel.shape.cols == 16 &&
            panel.a == expected.a && panel.bt == expected.bt,
            "deferred last panel differs from dense donor bytes");
    const auto emulated = fullk::emulate_warp(panel);
    const auto reference = fullk::reference(expected);
    require(emulated.transcript == reference.transcript && emulated.final_c == reference.final_c,
            "last-panel arithmetic differs from dense reference");
    return input;
}

void stale_bt(const Input& old) {
    Matrix dest;
    expect_invalid([&] { pearl::copy_cached_noisy_bt(old.noisy.bt_resident_stamp, dest); },
                   "stale Bt stamp accepted");
    auto copy = old;
    // Use the descriptor's own valid anchor, including when its width returns.
    expect_invalid([&] { (void)last_panel(copy); }, "stale Bt panel accepted");
}

void stale_signal(const Input& old) {
    Matrix dest;
    expect_invalid([&] { pearl::copy_cached_signal(old.signal_stamp, old.signal_attempt, dest); },
                   "stale A stamp or index accepted");
    auto copy = old;
    expect_invalid([&] { (void)last_panel(copy); }, "stale A panel accepted");
}

void check_width_change(const Input& a, const Input& b) {
    require(a.job_key == b.job_key && a.signal_stamp == b.signal_stamp &&
            a.signal_a == b.signal_a && a.commitment_a == b.commitment_a &&
            a.mutation_rows == b.mutation_rows, "signal A changed with width");
    require(a.commitment_b != b.commitment_b && a.b_noise_seed != b.b_noise_seed &&
            a.a_noise_seed != b.a_noise_seed &&
            a.noisy.bt_resident_stamp != b.noisy.bt_resident_stamp,
            "width change did not refresh Bt and noise seeds");
    stale_bt(a);
}

void sequence(pearl::Request req, fullk::Shape second) {
    const auto initial = observe(req);
    auto next = req;
    next.shape = second;
    const auto changed = observe(next);
    check_width_change(initial, changed);
    auto returned = observe(req);
    check_width_change(changed, returned);
    require(initial.commitment_b == returned.commitment_b &&
            initial.b_noise_seed == returned.b_noise_seed &&
            initial.a_noise_seed == returned.a_noise_seed &&
            initial.noisy.bt_resident_stamp != returned.noisy.bt_resident_stamp,
            "return to original width reused the old identity or changed the contents");
    stale_bt(initial);
    auto wrong = returned;
    wrong.noisy.bt_resident_stamp = initial.noisy.bt_resident_stamp;
    expect_invalid([&] { (void)last_panel(wrong); }, "old stamp accepted on a current panel");
    (void)last_panel(returned);
    std::cout << "{\"stage\":\"width\",\"first\":" << req.shape.cols
              << ",\"second\":" << second.cols << ",\"attempt\":" << req.attempt_index
              << ",\"a_reused\":true,\"bt_refreshed\":true,\"stale_rejected\":true}\n";
}

void job_and_attempt_rollback(pearl::Request req) {
    const auto initial = observe(req);
    req.attempt_index = 1;
    const auto advanced = observe(req);
    require(initial.signal_stamp == advanced.signal_stamp, "unexpected A reset on advance");
    stale_signal(initial); // Same stamp, old attempt.
    req.attempt_index = 0;
    const auto rollback = observe(req);
    require(rollback.signal_stamp != advanced.signal_stamp &&
            rollback.signal_a == initial.signal_a &&
            rollback.mutation_rows == initial.mutation_rows &&
            initial.noisy.bt_resident_stamp == advanced.noisy.bt_resident_stamp &&
            initial.noisy.bt_resident_stamp == rollback.noisy.bt_resident_stamp,
            "rollback did not restore A or unnecessarily replaced Bt");
    stale_signal(advanced);
    stale_signal(initial); // Same attempt, old stamp.
    req.header[0] ^= 1;
    const auto changed = observe(req);
    require(changed.job_key != rollback.job_key && changed.signal_stamp != rollback.signal_stamp &&
            changed.commitment_a != rollback.commitment_a &&
            changed.noisy.bt_resident_stamp != rollback.noisy.bt_resident_stamp,
            "job change did not replace both identities");
    stale_signal(rollback);
    stale_bt(rollback);
    std::cout << "{\"stage\":\"rollback\",\"cols\":" << req.shape.cols
              << ",\"job_reset\":true,\"later_attempt_rejected\":true}\n";
}

} // namespace

int main() {
    try {
        const auto& fixture = neuro::pearl_golden::fixtures.back();
        pearl::Request req;
        req.header.assign(fixture.header.begin(), fixture.header.end());
        req.seed.assign(fixture.seed.begin(), fixture.seed.end());
        req.cert_version = 3;
        req.defer_a_noise = req.narrow_deferred = true;
        for (const auto first : {baseline, geo1}) {
            req.shape = first;
            req.attempt_index = 0;
            job_and_attempt_rollback(req);
            const auto other = first.cols == baseline.cols ? geo1 : baseline;
            sequence(req, other);
            req.attempt_index = pearl::max_attempts - 1;
            sequence(req, other);
        }
        std::cout << "{\"stage\":\"complete\",\"passed\":true,\"gpu_execution\":false,"
                     "\"proof_generation\":false}\n";
        return 0;
    } catch (const std::exception& error) {
        std::cerr << "geo1_cache: " << error.what() << '\n';
        return 1;
    }
}
