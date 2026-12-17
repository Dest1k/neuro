// SPDX-License-Identifier: MIT
// Compares the portable one-block keyed digest and A-noise row with the pinned
// donor. No GPU and no pool.
#include "neuro/noise_row.hpp"
#include "neuro/pearl_input.hpp"

#include <blake3.h>
#include <cp_noise.h>

#include <algorithm>
#include <cstdint>
#include <iostream>
#include <stdexcept>
#include <string>
#include <vector>

namespace {

void digest_pinned(const std::uint8_t key[32], const std::uint8_t msg[64], std::uint8_t out[32]) {
    blake3_hasher hasher;
    blake3_hasher_init_keyed(&hasher, key);
    blake3_hasher_update(&hasher, msg, 64);
    blake3_hasher_finalize(&hasher, out, 32);
}

void require(bool condition, const std::string& message) {
    if (!condition) throw std::runtime_error(message);
}

}  // namespace

int main() {
    try {
        int digest_checks = 0;
        for (int prepend = 0; prepend < 2; ++prepend) {
            for (int index = 0; index < 4096; ++index) {
                std::uint8_t key[32];
                std::uint8_t label[32];
                for (int byte = 0; byte < 32; ++byte) {
                    key[byte] = static_cast<std::uint8_t>((index * 17 + prepend * 3 + byte * 13) & 255);
                    label[byte] = static_cast<std::uint8_t>((index + byte * 9 + prepend) & 255);
                }
                std::uint8_t msg[64];
                std::uint8_t actual[32];
                std::uint8_t expected[32];
                neuro::noise::noise_message(index, prepend, label, msg);
                neuro::noise::keyed_digest_64(key, msg, actual);
                digest_pinned(key, msg, expected);
                require(std::equal(actual, actual + 32, expected),
                        "keyed digest mismatch at index " + std::to_string(index));
                neuro::noise::keyed_digest_64<true>(key, msg, actual);
                require(std::equal(actual, actual + 32, expected),
                        "fixed digest mismatch at index " + std::to_string(index));
                ++digest_checks;
            }
        }

        std::uint8_t seed[32];
        for (int byte = 0; byte < 32; ++byte) seed[byte] = static_cast<std::uint8_t>(byte * 5 + 7);
        std::vector<std::uint32_t> actual_pairs(static_cast<std::size_t>(neuro::noise::kInner) * 2);
        std::vector<std::uint32_t> expected_pairs(actual_pairs.size());
        neuro::noise::perm_pairs(PEARL_SEED_LABEL_A, seed, neuro::noise::kInner, neuro::noise::kRank,
                                 actual_pairs.data());
        pearl_build_perm_pairs_a(seed, neuro::noise::kInner, neuro::noise::kRank, expected_pairs.data());
        require(actual_pairs == expected_pairs, "A permutation pairs differ from the donor");

        // The compact encoding must preserve every index in donor order.
        std::vector<std::uint8_t> compact(actual_pairs.size() + 2, 0xff);
        for (int col = 0; col < neuro::noise::kInner; col += 8)
            neuro::noise::compact_perm_group(col, PEARL_SEED_LABEL_A, seed, compact.data() + 1);
        require(compact.front() == 0xff && compact.back() == 0xff, "packed pairs overran the output");
        require(std::equal(expected_pairs.begin(), expected_pairs.end(), compact.begin() + 1),
                "packed A permutation indices differ from the donor");

        constexpr int rows = 128;
        std::vector<std::int8_t> signal(static_cast<std::size_t>(rows) * neuro::noise::kInner);
        for (std::size_t i = 0; i < signal.size(); ++i)
            signal[i] = static_cast<std::int8_t>((static_cast<int>(i) % 29) - 14);
        std::vector<std::int8_t> actual_row(neuro::noise::kInner);
        std::vector<std::int8_t> expected_row(neuro::noise::kInner);
        std::vector<std::int8_t> uniform(neuro::noise::kRank);
        std::vector<std::int8_t> donor_uniform(neuro::noise::kRank);
        std::vector<std::int8_t> donor_noise(neuro::noise::kInner);
        int row_checks = 0;
        for (int row = 0; row < rows; ++row) {
            const auto* signal_row = signal.data() + static_cast<std::size_t>(row) * neuro::noise::kInner;
            neuro::noise::fuse_row_a(row, neuro::noise::kInner, neuro::noise::kRank, PEARL_SEED_LABEL_A, seed,
                                     actual_pairs.data(), signal_row, actual_row.data(), uniform.data());
            pearl_fuse_noise_row_a_buf(row, neuro::noise::kInner, neuro::noise::kRank, seed, expected_pairs.data(),
                                       signal_row, expected_row.data(), donor_uniform.data(), donor_noise.data());
            require(actual_row == expected_row, "fused A row differs at " + std::to_string(row));
            ++row_checks;
        }

        neuro::pearl::Request request;
        request.shape = {1024, 1024};
        request.cert_version = 3;
        request.header.assign(neuro::pearl::header_bytes, 0);
        request.seed.assign(neuro::pearl::attempt_seed_bytes, 0);
        for (int i = 0; i < neuro::pearl::header_bytes; ++i)
            request.header[static_cast<std::size_t>(i)] = static_cast<std::uint8_t>((i * 7 + 11) & 255);
        for (int i = 0; i < neuro::pearl::attempt_seed_bytes; ++i)
            request.seed[static_cast<std::size_t>(i)] = static_cast<std::uint8_t>((i * i * 13 + i * 17 + 29) & 255);
        request.attempt_index = 7;
        const auto prepared = neuro::pearl::prepare_zero_b(request);
        std::vector<std::uint32_t> job_pairs(static_cast<std::size_t>(neuro::noise::kInner) * 2);
        neuro::noise::perm_pairs(PEARL_SEED_LABEL_A, prepared.a_noise_seed.data(), neuro::noise::kInner,
                                 neuro::noise::kRank, job_pairs.data());
        std::vector<std::int8_t> job_row(neuro::noise::kInner);
        int matrix_rows = 0;
        for (int row = 0; row < prepared.noisy.shape.rows; ++row) {
            const auto offset = static_cast<std::size_t>(row) * neuro::noise::kInner;
            neuro::noise::fuse_row_a(row, neuro::noise::kInner, neuro::noise::kRank, PEARL_SEED_LABEL_A,
                                     prepared.a_noise_seed.data(), job_pairs.data(),
                                     prepared.signal_a.data() + offset, job_row.data(), uniform.data());
            require(std::equal(job_row.begin(), job_row.end(), prepared.noisy.a.begin() + static_cast<std::ptrdiff_t>(offset)),
                    "prepared noisy A differs at row " + std::to_string(row));
            ++matrix_rows;
        }

        request.defer_a_noise = true;
        auto deferred = neuro::pearl::prepare_zero_b(request);
        require(deferred.signal_a == prepared.signal_a, "deferred signal changed");
        require(deferred.a_noise_seed == prepared.a_noise_seed, "deferred A seed changed");
        require(deferred.commitment_a == prepared.commitment_a, "deferred commitment changed");
        require(deferred.signal_stamp != 0, "signal stamp must be nonzero");
        neuro::pearl::fuse_noisy_a(deferred);
        require(deferred.noisy.a == prepared.noisy.a, "deferred fuse does not match the inline fuse");

        request.narrow_deferred = true;
        request.attempt_index = 7;
        auto same_attempt = neuro::pearl::prepare_zero_b(request);
        require(same_attempt.signal_a.empty(), "cached attempt must not copy signal A");
        require(same_attempt.signal_bt.empty(), "narrow path must not zero-fill signal Bt");
        require(same_attempt.noisy.a.empty() && same_attempt.noisy.bt.empty(),
                "narrow path must not copy noisy matrices");
        require(same_attempt.signal_stamp == prepared.signal_stamp, "stamp changed on the same attempt");
        require(same_attempt.commitment_a == prepared.commitment_a, "same-attempt commitment changed");
        require(same_attempt.noisy.bt_resident_stamp != 0, "Bt stamp must stay set");

        request.attempt_index = 8;
        auto one_row = neuro::pearl::prepare_zero_b(request);
        const auto narrow_row_bytes = one_row.signal_a.size();
        require(narrow_row_bytes == static_cast<std::size_t>(neuro::noise::kInner),
                "the next attempt must return one signal row");
        require(one_row.changed_row >= 0 && one_row.changed_row < 1024, "changed row out of range");
        require(one_row.signal_bt.empty() && one_row.noisy.a.empty() && one_row.noisy.bt.empty(),
                "a one-row attempt still copied a 4 MiB matrix");
        request.narrow_deferred = false;
        request.defer_a_noise = false;
        auto full_next = neuro::pearl::prepare_zero_b(request);
        const auto row_offset = static_cast<std::size_t>(one_row.changed_row) * neuro::noise::kInner;
        require(std::equal(one_row.signal_a.begin(), one_row.signal_a.end(),
                           full_next.signal_a.begin() + static_cast<std::ptrdiff_t>(row_offset)),
                "narrow signal row differs from the full replay");
        require(one_row.signal_stamp == full_next.signal_stamp, "one-row stamp differs");
        require(one_row.signal_attempt == 8 && full_next.signal_attempt == 8, "signal attempt was not recorded");
        require(one_row.a_noise_seed == full_next.a_noise_seed, "one-row A seed differs");
        require(one_row.commitment_a == full_next.commitment_a, "one-row commitment differs");
        neuro::pearl::fuse_noisy_a(one_row);
        require(one_row.signal_a == full_next.signal_a, "materialized signal differs");
        require(one_row.signal_bt == full_next.signal_bt, "materialized zero Bt differs");
        require(one_row.noisy.a == full_next.noisy.a, "materialized noisy A differs");
        require(one_row.noisy.bt == full_next.noisy.bt, "materialized noisy Bt differs");

        request.narrow_deferred = true;
        request.defer_a_noise = true;
        request.attempt_index = 10;
        auto jumped = neuro::pearl::prepare_zero_b(request);
        require(jumped.signal_a.size() == full_next.signal_a.size(),
                "a multi-row jump must return the full signal");
        request.narrow_deferred = false;
        request.defer_a_noise = false;
        auto full_jump = neuro::pearl::prepare_zero_b(request);
        require(jumped.signal_a == full_jump.signal_a, "jumped signal differs from the full replay");
        require(jumped.commitment_a == full_jump.commitment_a, "jumped commitment differs");
        request.narrow_deferred = true;
        request.defer_a_noise = true;
        request.attempt_index = 0;
        request.seed[0] ^= 0xa5;
        auto initial = neuro::pearl::prepare_zero_b(request);
        require(initial.signal_a.size() == neuro::noise::kInner && initial.signal_attempt == 0 &&
                initial.signal_stamp != jumped.signal_stamp && initial.changed_row >= 0 &&
                initial.changed_row < request.shape.rows, "initial sparse signal");
        const auto initial_row = initial.signal_a;
        neuro::pearl::fuse_noisy_a(initial);
        request.defer_a_noise = request.narrow_deferred = false;
        const auto dense = neuro::pearl::prepare_zero_b(request);
        require(initial.noisy.a == dense.noisy.a && initial.signal_a == dense.signal_a,
                "sparse reconstruction for a new seed");
        for (int r = 0; r < request.shape.rows; ++r) {
            const auto start = dense.signal_a.begin() + r * neuro::noise::kInner;
            if (r == initial.changed_row)
                require(std::equal(initial_row.begin(), initial_row.end(), start), "initial row bytes");
            else
                require(std::all_of(start, start + neuro::noise::kInner, [](auto v) { return !v; }),
                        "stale row in initial signal");
        }
        request.narrow_deferred = true;
        request.defer_a_noise = false;
        bool rejected_narrow = false;
        try {
            neuro::pearl::prepare_zero_b(request);
        } catch (const std::invalid_argument&) {
            rejected_narrow = true;
        }
        require(rejected_narrow, "narrow_deferred without defer_a_noise was accepted");

        std::cout << "{\"schema\":\"neuro.noise_row_test.v1\",\"status\":\"PASS\","
                  << "\"digest_checks\":" << digest_checks
                  << ",\"row_checks\":" << row_checks
                  << ",\"matrix_rows\":" << matrix_rows
                  << ",\"narrow_row_bytes\":" << narrow_row_bytes
                  << ",\"gpu_execution\":false,\"live_pool\":false}\n";
        return 0;
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
