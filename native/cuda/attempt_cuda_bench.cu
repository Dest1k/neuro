// SPDX-License-Identifier: MIT
// Host wall time for 64 zero-B attempts. The host-fused path uploads noisy A.
// The device-fused path keeps signal resident and fuses A on the GPU.
// Not a hashrate and not a pool share.
#include "neuro/mining_cuda.hpp"
#include "neuro/pearl_input.hpp"

#include <cp_noise.h>

#include <algorithm>
#include <chrono>
#include <cstdint>
#include <iomanip>
#include <iostream>
#include <stdexcept>
#include <string>
#include <vector>

namespace {

neuro::pearl::Request request_1024() {
    neuro::pearl::Request request;
    request.shape = {1024, 1024};
    request.cert_version = 3;
    request.header.assign(neuro::pearl::header_bytes, 0);
    request.seed.assign(neuro::pearl::attempt_seed_bytes, 0);
    for (int i = 0; i < neuro::pearl::header_bytes; ++i)
        request.header[static_cast<std::size_t>(i)] = static_cast<std::uint8_t>((i * 7 + 11) & 255);
    for (int i = 0; i < neuro::pearl::attempt_seed_bytes; ++i)
        request.seed[static_cast<std::size_t>(i)] =
            static_cast<std::uint8_t>((i * i * 13 + i * 17 + 29) & 255);
    return request;
}

std::uint64_t transcript_digest(const std::vector<std::uint32_t>& words) {
    std::uint64_t mix = 14695981039346656037ull;
    for (const std::uint32_t word : words) {
        mix ^= word;
        mix *= 1099511628211ull;
    }
    return mix;
}

std::uint64_t run_sample(bool defer, std::vector<std::uint64_t>& digests, double& prepare_seconds,
                         double& compute_seconds) {
    auto request = request_1024();
    request.defer_a_noise = defer;
    request.narrow_deferred = defer;
    std::uint64_t sink = 0;
    prepare_seconds = 0;
    compute_seconds = 0;
    digests.assign(neuro::pearl::max_attempts, 0);
    for (std::uint32_t index = 0; index < neuro::pearl::max_attempts; ++index) {
        request.attempt_index = index;
        const auto prepare_started = std::chrono::steady_clock::now();
        auto prepared = neuro::pearl::prepare_zero_b(request);
        prepare_seconds += std::chrono::duration<double>(std::chrono::steady_clock::now() - prepare_started).count();
        neuro::fullk::Input input = prepared.noisy;
        if (defer) {
            input.device_fuse_a = true;
            input.signal_a.swap(prepared.signal_a);
            input.a_noise_seed = prepared.a_noise_seed;
            std::copy(PEARL_SEED_LABEL_A, PEARL_SEED_LABEL_A + 32, input.a_noise_label.begin());
            input.signal_stamp = prepared.signal_stamp;
            input.signal_attempt = index;
            input.changed_row = prepared.changed_row;
        }
        const auto compute_started = std::chrono::steady_clock::now();
        const auto output = neuro::host::compute_cuda(input, 0);
        compute_seconds += std::chrono::duration<double>(std::chrono::steady_clock::now() - compute_started).count();
        if (output.transcript.empty()) throw std::runtime_error("empty transcript");
        digests[index] = transcript_digest(output.transcript);
        sink += output.transcript.front();
        sink += prepared.commitment_a[0];
        sink += prepared.commitment_b[0];
    }
    return sink;
}

}  // namespace

int main() {
    try {
        std::vector<std::uint64_t> host_words;
        std::vector<std::uint64_t> device_words;
        std::cout << std::setprecision(8);
        for (int sample = 0; sample < 3; ++sample) {
            double prepare_seconds = 0;
            double compute_seconds = 0;
            const auto started = std::chrono::steady_clock::now();
            const auto sink = run_sample(false, host_words, prepare_seconds, compute_seconds);
            const double seconds = std::chrono::duration<double>(std::chrono::steady_clock::now() - started).count();
            std::cout << "path=host_fused sample=" << sample << " seconds=" << seconds
                      << " prepare_seconds=" << prepare_seconds
                      << " compute_seconds=" << compute_seconds
                      << " attempts=64 sink=" << sink << '\n';
        }
        for (int sample = 0; sample < 3; ++sample) {
            double prepare_seconds = 0;
            double compute_seconds = 0;
            const auto started = std::chrono::steady_clock::now();
            const auto sink = run_sample(true, device_words, prepare_seconds, compute_seconds);
            const double seconds = std::chrono::duration<double>(std::chrono::steady_clock::now() - started).count();
            std::cout << "path=device_fused sample=" << sample << " seconds=" << seconds
                      << " prepare_seconds=" << prepare_seconds
                      << " compute_seconds=" << compute_seconds
                      << " attempts=64 sink=" << sink << '\n';
        }
        if (host_words != device_words) {
            for (std::size_t index = 0; index < host_words.size(); ++index) {
                if (host_words[index] != device_words[index])
                    throw std::runtime_error("device-fused transcript differs at attempt " +
                                             std::to_string(index));
            }
            throw std::runtime_error("device-fused transcript differs");
        }
        std::cout << "transcript_digest_equal=true gpu_execution_observed=true live_pool=false\n";
        return 0;
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
