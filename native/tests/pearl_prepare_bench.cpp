// SPDX-License-Identifier: MIT
// Manual interval for one 1024x1024 zero-B generation, attempts 0..63.
// Not a hashrate, a pool share, or a ctest. Build it and run it explicitly.
#include "neuro/pearl_input.hpp"

#include <chrono>
#include <cstdint>
#include <iostream>
#include <stdexcept>

int main() {
    try {
        neuro::pearl::Request request;
        request.shape = {1024, 1024};
        request.cert_version = 3;
        request.header.assign(neuro::pearl::header_bytes, 0);
        request.seed.assign(neuro::pearl::attempt_seed_bytes, 0);
        for (int i = 0; i < neuro::pearl::header_bytes; ++i)
            request.header[static_cast<std::size_t>(i)] =
                static_cast<std::uint8_t>((i * 7 + 11) & 255);
        for (int i = 0; i < neuro::pearl::attempt_seed_bytes; ++i)
            request.seed[static_cast<std::size_t>(i)] =
                static_cast<std::uint8_t>((i * i * 13 + i * 17 + 29) & 255);

        std::uint64_t sink = 0;
        for (int sample = 0; sample < 3; ++sample) {
            const auto started = std::chrono::steady_clock::now();
            for (std::uint32_t index = 0; index < neuro::pearl::max_attempts; ++index) {
                request.attempt_index = index;
                const auto prepared = neuro::pearl::prepare_zero_b(request);
                sink += static_cast<std::uint8_t>(prepared.noisy.a.back());
                sink += prepared.commitment_a[0];
                sink += prepared.commitment_b[0];
                sink += static_cast<std::uint64_t>(prepared.mutation_rows.size());
            }
            const auto seconds = std::chrono::duration<double>(
                std::chrono::steady_clock::now() - started).count();
            std::cout << "sample=" << sample << " seconds=" << seconds
                      << " attempts=64 shape=1024x1024 sink=" << sink << '\n';
        }
        return 0;
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
