// SPDX-License-Identifier: MIT
// One synthetic compact series with no GPU, network, files or hot logging.
#include "neuro/pearl_input.hpp"

#include "blake3.h"

#include <array>
#include <chrono>
#include <cstdint>
#include <iomanip>
#include <iostream>
#include <stdexcept>
#include <vector>

namespace {

void add_u32(blake3_hasher& hasher, std::uint32_t value) {
    std::array<std::uint8_t, 4> bytes{};
    for (unsigned index = 0; index < bytes.size(); ++index)
        bytes[index] = static_cast<std::uint8_t>(value >> (8 * index));
    blake3_hasher_update(&hasher, bytes.data(), bytes.size());
}

void add_u64(blake3_hasher& hasher, std::uint64_t value) {
    std::array<std::uint8_t, 8> bytes{};
    for (unsigned index = 0; index < bytes.size(); ++index)
        bytes[index] = static_cast<std::uint8_t>(value >> (8 * index));
    blake3_hasher_update(&hasher, bytes.data(), bytes.size());
}

void add_bytes(blake3_hasher& hasher, const std::vector<std::int8_t>& bytes) {
    add_u64(hasher, bytes.size());
    if (!bytes.empty()) blake3_hasher_update(&hasher, bytes.data(), bytes.size());
}

void add_ints(blake3_hasher& hasher, const std::vector<int>& values) {
    add_u64(hasher, values.size());
    for (const int value : values) add_u32(hasher, static_cast<std::uint32_t>(value));
}

void add_input(blake3_hasher& hasher, const neuro::fullk::Input& input) {
    add_u32(hasher, static_cast<std::uint32_t>(input.shape.rows));
    add_u32(hasher, static_cast<std::uint32_t>(input.shape.cols));
    add_bytes(hasher, input.a);
    add_bytes(hasher, input.bt);
    add_u64(hasher, input.bt_resident_stamp);
    add_u32(hasher, input.device_fuse_a);
    add_bytes(hasher, input.signal_a);
    blake3_hasher_update(&hasher, input.a_noise_seed.data(), input.a_noise_seed.size());
    blake3_hasher_update(&hasher, input.a_noise_label.data(), input.a_noise_label.size());
    add_u64(hasher, input.signal_stamp);
    add_u32(hasher, input.signal_attempt);
    add_u32(hasher, static_cast<std::uint32_t>(input.changed_row));
    add_u32(hasher, input.device_jackpot);
    blake3_hasher_update(&hasher, input.jackpot_bound.data(), input.jackpot_bound.size());
    add_ints(hasher, input.signal_rows);
}

void add_prepared(blake3_hasher& hasher, const neuro::pearl::PreparedInput& prepared) {
    add_input(hasher, prepared.noisy);
    add_bytes(hasher, prepared.signal_a);
    add_bytes(hasher, prepared.signal_bt);
    blake3_hasher_update(&hasher, prepared.job_key.data(), prepared.job_key.size());
    blake3_hasher_update(&hasher, prepared.commitment_a.data(), prepared.commitment_a.size());
    blake3_hasher_update(&hasher, prepared.commitment_b.data(), prepared.commitment_b.size());
    blake3_hasher_update(&hasher, prepared.a_noise_seed.data(), prepared.a_noise_seed.size());
    blake3_hasher_update(&hasher, prepared.b_noise_seed.data(), prepared.b_noise_seed.size());
    add_u32(hasher, static_cast<std::uint32_t>(prepared.changed_row));
    add_ints(hasher, prepared.mutation_rows);
    blake3_hasher_update(&hasher, prepared.row_seed.data(), prepared.row_seed.size());
    add_u64(hasher, prepared.signal_stamp);
    add_u32(hasher, prepared.signal_attempt);
}

} // namespace

int main() {
    try {
        neuro::pearl::Request request;
        request.shape = {1536, 5120};
        request.cert_version = 3;
        request.defer_a_noise = request.narrow_deferred = true;
        request.header.assign(neuro::pearl::header_bytes, 0);
        request.seed.assign(neuro::pearl::attempt_seed_bytes, 0);
        for (int i = 0; i < neuro::pearl::header_bytes; ++i)
            request.header[static_cast<std::size_t>(i)] = static_cast<std::uint8_t>((i * 7 + 11) & 255);
        for (int i = 0; i < neuro::pearl::attempt_seed_bytes; ++i)
            request.seed[static_cast<std::size_t>(i)] = static_cast<std::uint8_t>((i * 13 + 17) & 255);

        std::vector<neuro::pearl::PreparedInput> outputs;
        outputs.reserve(neuro::pearl::max_attempts);
        const auto started = std::chrono::steady_clock::now();
        for (std::uint32_t index = 0; index < neuro::pearl::max_attempts; ++index) {
            request.attempt_index = index;
            outputs.push_back(neuro::pearl::prepare_zero_b(request));
        }
        const auto elapsed = std::chrono::duration_cast<std::chrono::nanoseconds>(
            std::chrono::steady_clock::now() - started).count();

        blake3_hasher hasher;
        blake3_hasher_init(&hasher);
        for (const auto& prepared : outputs) add_prepared(hasher, prepared);
        std::array<std::uint8_t, 32> digest{};
        blake3_hasher_finalize(&hasher, digest.data(), digest.size());
        std::cout << "ns=" << elapsed << " digest=" << std::hex << std::setfill('0');
        for (const auto byte : digest) std::cout << std::setw(2) << static_cast<unsigned>(byte);
        std::cout << '\n';
        return 0;
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
