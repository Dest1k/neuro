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

        std::cout << "{\"schema\":\"neuro.noise_row_test.v1\",\"status\":\"PASS\","
                  << "\"digest_checks\":" << digest_checks
                  << ",\"row_checks\":" << row_checks
                  << ",\"matrix_rows\":" << matrix_rows
                  << ",\"gpu_execution\":false,\"live_pool\":false}\n";
        return 0;
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
