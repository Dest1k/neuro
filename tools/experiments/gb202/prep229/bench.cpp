// SPDX-License-Identifier: MIT
// Synthetic compact host calls. No GPU, network, files or in-loop logging.
#include "neuro/pearl_input.hpp"

#include "blake3.h"

#include <array>
#include <chrono>
#include <ctime>
#include <utility>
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

using Clock = std::chrono::steady_clock;

std::int64_t cpu_ns() {
    timespec t{};
    if (clock_gettime(CLOCK_THREAD_CPUTIME_ID, &t) != 0)
        throw std::runtime_error("missing thread CPU clock");
    return static_cast<std::int64_t>(t.tv_sec) * 1000000000 + t.tv_nsec;
}

struct Phase {
    std::int64_t elapsed = 0;
    int count = 0;
    void add(Clock::time_point begin, Clock::time_point end) {
        elapsed += std::chrono::duration_cast<std::chrono::nanoseconds>(end - begin).count();
        ++count;
    }
    void print(const char* label) const {
        std::cout << label << " " << count << " " << elapsed << '\n';
    }
};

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

        static_assert(neuro::pearl::max_attempts == 64);
        Phase empty, cold, transition, resume, jump_start, jump;
        blake3_hasher hasher;
        blake3_hasher_init(&hasher);
        for (int i = 0; i < 4096; ++i) {
            const auto start = Clock::now();
            empty.add(start, Clock::now());
        }
        // Exclude serialization, consumption and container growth from each wall interval.
        std::vector<neuro::pearl::PreparedInput> batch;
        batch.reserve(32);
        const auto flush = [&] {
            for (const auto& out : batch) add_prepared(hasher, out);
            batch.clear();
        };
        const auto prepare = [&](std::uint32_t index) {
            auto copy = request;
            copy.attempt_index = index;
            return neuro::pearl::prepare_zero_b(copy);
        };
        const auto measure = [&](std::uint32_t index, Phase& phase) {
            const auto started = Clock::now();
            auto out = prepare(index);
            phase.add(started, Clock::now());
            batch.push_back(std::move(out));
        };
        // One thread-clock interval per second half-series. Calling clock_gettime
        // inside each timed operation can itself dominate short calls on a VM.
        std::int64_t second_cpu = 0;
        Phase second_wall;
        for (int series = 0; series < 9; ++series) {
            request.seed[0] = static_cast<std::uint8_t>(17 + series);
            measure(0, series == 0 ? cold : transition);
            for (std::uint32_t i = 1; i < 32; ++i) measure(i, resume);
            flush();
            const auto thread_start = cpu_ns();
            const auto begin = Clock::now();
            for (std::uint32_t i = 32; i < 64; ++i) batch.push_back(prepare(i));
            second_wall.add(begin, Clock::now());
            second_cpu += cpu_ns() - thread_start;
            flush();
        }
        request.seed[0] = 26;
        measure(0, jump_start);
        for (std::uint32_t i = 4; i < 64; i += 4) {
            measure(i, jump);
            flush();
        }
        empty.print("empty");
        cold.print("cold");
        transition.print("transition");
        resume.print("resume");
        jump_start.print("jump_start");
        jump.print("jump4");
        std::cout << "second_wall 288 " << second_wall.elapsed << '\n'
                  << "second_cpu 288 " << second_cpu << '\n';
        std::array<std::uint8_t, 32> digest{};
        blake3_hasher_finalize(&hasher, digest.data(), digest.size());
        std::cout << "digest " << std::hex << std::setfill('0');
        for (const auto byte : digest) std::cout << std::setw(2) << static_cast<unsigned>(byte);
        std::cout << '\n';
        return 0;
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
