// SPDX-License-Identifier: MIT
// Exact GPU A-noise fuse against the pinned donor, plus a resident kernel interval.
// Not a hashrate and not a pool share.
#include "noise_fuse.cuh"
#include "neuro/fullk_cuda.cuh"
#include "neuro/pearl_input.hpp"

#include <cp_noise.h>
#include <cuda_runtime.h>

#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <iostream>
#include <memory>
#include <stdexcept>
#include <string>
#include <vector>

namespace {

void check_cuda(cudaError_t error, const char* operation) {
    if (error != cudaSuccess)
        throw std::runtime_error(std::string(operation) + ": " + cudaGetErrorString(error));
}

neuro::pearl::PreparedInput prepare(int rows, int cols, std::uint32_t attempt) {
    neuro::pearl::Request request;
    request.shape = {rows, cols};
    request.cert_version = 3;
    request.header.assign(neuro::pearl::header_bytes, 0);
    request.seed.assign(neuro::pearl::attempt_seed_bytes, 0);
    for (int i = 0; i < neuro::pearl::header_bytes; ++i)
        request.header[static_cast<std::size_t>(i)] = static_cast<std::uint8_t>((i * 7 + 11) & 255);
    for (int i = 0; i < neuro::pearl::attempt_seed_bytes; ++i)
        request.seed[static_cast<std::size_t>(i)] =
            static_cast<std::uint8_t>((i * i * 13 + i * 17 + 29) & 255);
    request.attempt_index = attempt;
    return neuro::pearl::prepare_zero_b(request);
}

template <class T>
T* device_alloc(std::size_t count) {
    T* pointer = nullptr;
    check_cuda(cudaMalloc(reinterpret_cast<void**>(&pointer), count * sizeof(T)), "cudaMalloc");
    return pointer;
}

void compare_bytes(const std::vector<std::int8_t>& actual, const std::vector<std::int8_t>& expected,
                   const char* name) {
    if (actual.size() != expected.size()) throw std::runtime_error(std::string(name) + " size");
    for (std::size_t i = 0; i < actual.size(); ++i) {
        if (actual[i] != expected[i])
            throw std::runtime_error(std::string(name) + " mismatch at " + std::to_string(i));
    }
}

constexpr int compact_repeats = 64;

struct EventPair {
    EventPair() = default;
    EventPair(const EventPair&) = delete;
    EventPair& operator=(const EventPair&) = delete;
    cudaEvent_t start{};
    cudaEvent_t stop{};
    ~EventPair() {
        if (start) cudaEventDestroy(start);
        if (stop) cudaEventDestroy(stop);
    }
};

int check_shape(int device, int rows, int cols, std::uint32_t attempt, bool fuse_only = false) {
    const auto prepared = prepare(rows, cols, attempt);
    const std::size_t a_count = prepared.noisy.a.size();
    const std::size_t bt_count = prepared.noisy.bt.size();
    const auto transcript_count = neuro::fullk::transcript_words(prepared.noisy.shape);
    auto* signal = device_alloc<std::int8_t>(a_count);
    auto* noisy = device_alloc<std::int8_t>(a_count);
    auto* pairs = device_alloc<std::uint32_t>(static_cast<std::size_t>(neuro::fullk::inner) * 2);
    auto* uniform = device_alloc<std::int8_t>(static_cast<std::size_t>(rows) * neuro::fullk::rank);
    check_cuda(cudaMemcpy(signal, prepared.signal_a.data(), a_count, cudaMemcpyHostToDevice), "upload signal");
    check_cuda(cudaMemset(noisy, 0x5a, a_count), "poison noisy A");
    check_cuda(launch_fuse_noisy_a(signal, prepared.a_noise_seed.data(), PEARL_SEED_LABEL_A, rows,
                                   neuro::fullk::inner, neuro::fullk::rank, pairs, uniform, noisy, nullptr),
               "launch A-noise fuse");
    std::vector<std::int8_t> got(a_count);
    check_cuda(cudaMemcpy(got.data(), noisy, a_count, cudaMemcpyDeviceToHost), "download noisy A");
    compare_bytes(got, prepared.noisy.a, "noisy A");
    if (fuse_only) {
        cudaFree(signal);
        cudaFree(noisy);
        cudaFree(pairs);
        cudaFree(uniform);
        return static_cast<int>(a_count);
    }
    auto* bt = device_alloc<std::int8_t>(bt_count);
    auto* transcript = device_alloc<std::uint32_t>(transcript_count);
    check_cuda(cudaMemcpy(bt, prepared.noisy.bt.data(), bt_count, cudaMemcpyHostToDevice), "upload Bt");
    check_cuda(neuro::fullk::launch_fullk(noisy, bt, transcript, nullptr, prepared.noisy.shape, nullptr),
               "launch full-K");
    check_cuda(cudaDeviceSynchronize(), "synchronize fused full-K");
    std::vector<std::uint32_t> words(transcript_count);
    check_cuda(cudaMemcpy(words.data(), transcript, transcript_count * sizeof(std::uint32_t),
                          cudaMemcpyDeviceToHost),
               "download transcript");
    const auto expected = neuro::fullk::reference(prepared.noisy);
    if (words != expected.transcript) throw std::runtime_error("fused transcript differs from the scalar reference");
    cudaFree(signal);
    cudaFree(noisy);
    cudaFree(pairs);
    cudaFree(uniform);
    cudaFree(bt);
    cudaFree(transcript);
    return static_cast<int>(a_count + transcript_count);
}

int check_compact(double* timed_seconds = nullptr) {
    constexpr int rows = 1536, cols = 5120, inner = neuro::fullk::inner;
    constexpr int slots = 64;
    constexpr std::int8_t poison = 0x5a;
    constexpr std::size_t count = static_cast<std::size_t>(rows) * inner;
    struct FreeDevice {
        void operator()(void* p) const noexcept { cudaFree(p); }
    };
    using Bytes = std::unique_ptr<std::int8_t, FreeDevice>;
    // Guard slot 65 keeps the negative test in bounds even if validation regresses.
    std::vector<std::int8_t> packed((slots + 1) * inner, poison);
    std::vector<std::int8_t> got(count);
    std::vector<std::int8_t> logical(count);
    Bytes signal(device_alloc<std::int8_t>(packed.size()));
    Bytes uniform(device_alloc<std::int8_t>(rows * neuro::fullk::rank));
    Bytes noisy(device_alloc<std::int8_t>(count));
    std::unique_ptr<std::uint32_t, FreeDevice> pairs(device_alloc<std::uint32_t>(2 * inner));
    int compared = 0;
    for (const std::uint32_t attempt : {0u, 7u, 63u}) {
        const auto prepared = prepare(rows, cols, attempt);
        if (prepared.mutation_rows.size() != attempt + 1 || prepared.signal_a.size() != count)
            throw std::runtime_error("invalid compact CPU signal");
        CompactRows map{};
        std::fill(packed.begin(), packed.end(), poison);
        const auto assign = [&](int row, int slot) {
            if (row < 0 || row >= rows || slot < 1 || slot > slots)
                throw std::runtime_error("invalid compact test mapping");
            const int prior = map.slot[row];
            if (prior) std::fill_n(packed.data() + (prior - 1) * inner, inner, poison);
            std::copy_n(prepared.signal_a.data() + row * inner, inner, packed.data() + (slot - 1) * inner);
            map.slot[row] = static_cast<std::uint8_t>(slot);
        };
        for (std::size_t i = 0; i < prepared.mutation_rows.size(); ++i)
            assign(prepared.mutation_rows[i], static_cast<int>(i + 1));
        std::vector<std::uint32_t> expected_pairs(2 * inner);
        pearl_build_perm_pairs_a(prepared.a_noise_seed.data(), inner, neuro::fullk::rank, expected_pairs.data());
        std::vector<std::uint8_t> scratch(expected_pairs.size() * sizeof(std::uint32_t));
        const auto launch = [&](bool packed_output) {
            return launch_fuse_noisy_a(signal.get(), prepared.a_noise_seed.data(), PEARL_SEED_LABEL_A,
                                       rows, inner, neuro::fullk::rank, pairs.get(), uniform.get(),
                                       noisy.get(), nullptr, &map, packed_output);
        };
        const auto verify_packed = [&](const char* name) {
            check_cuda(cudaMemcpy(scratch.data(), pairs.get(), scratch.size(), cudaMemcpyDeviceToHost),
                       "download compact permutation pairs");
            if (!std::equal(expected_pairs.begin(), expected_pairs.end(), scratch.begin()) ||
                !std::all_of(scratch.begin() + 2 * inner, scratch.end(),
                             [](std::uint8_t x) { return x == 0xff; }))
                throw std::runtime_error("packed index bytes or trailing scratch mismatch");
            check_cuda(cudaMemcpy(got.data(), noisy.get(), count, cudaMemcpyDeviceToHost),
                       "download compact noisy A");
            // Walk physical 16-byte vectors in order. Decode the K64 slab,
            // row transpose and bank swizzle independently of the writer.
            std::fill(logical.begin(), logical.end(), poison);
            for (int v = 0; v < rows * inner / 16; ++v) {
                const int slab = v / (128 * 4);
                const int p = (slab / 64) * 128 + (v / 4) % 128;
                const int row = (p / 64) * 64 + (p % 8) * 8 + (p / 8) % 8;
                const int k = (slab % 64) * 64 + ((v % 4) ^ ((p / 2) % 4)) * 16;
                std::copy_n(got.data() + v * 16, 16, logical.data() + row * inner + k);
            }
            compare_bytes(logical, prepared.noisy.a, (std::string(name) + " packed").c_str());
        };
        const auto verify = [&](const char* name) {
            check_cuda(cudaMemcpy(signal.get(), packed.data(), packed.size(), cudaMemcpyHostToDevice),
                       "upload compact signal");
            for (const bool packed_output : {false, true}) {
                check_cuda(cudaMemset(noisy.get(), 0xa5, count), "poison compact output");
                check_cuda(cudaMemset(pairs.get(), 0xff, scratch.size()), "poison pair scratch");
                check_cuda(launch(packed_output), "launch compact A-noise fuse");
                if (packed_output) {
                    verify_packed(name);
                } else {
                    check_cuda(cudaMemcpy(got.data(), noisy.get(), count, cudaMemcpyDeviceToHost),
                               "download compact noisy A");
                    compare_bytes(got, prepared.noisy.a, name);
                }
                compared += static_cast<int>(count);
            }
        };
        verify("compact noisy A");
        if (attempt == 7) {
            if (timed_seconds) {
                check_cuda(launch(true), "warm compact packed fuse");
                // Drop warmup output before the start event in this same stream.
                // A missing timed write must not inherit a valid panel or indices.
                check_cuda(cudaMemsetAsync(noisy.get(), 0xa5, count, nullptr), "reset compact output");
                check_cuda(cudaMemsetAsync(pairs.get(), 0xff, scratch.size(), nullptr), "reset compact pairs");
                check_cuda(cudaStreamSynchronize(nullptr), "synchronize compact warmup");
                {
                    EventPair events;
                    check_cuda(cudaEventCreate(&events.start), "cudaEventCreate");
                    check_cuda(cudaEventCreate(&events.stop), "cudaEventCreate");
                    check_cuda(cudaEventRecord(events.start, nullptr), "record compact start");
                    for (int repeat = 0; repeat < compact_repeats; ++repeat)
                        check_cuda(launch(true), "timed compact packed fuse");
                    check_cuda(cudaEventRecord(events.stop, nullptr), "record compact stop");
                    check_cuda(cudaEventSynchronize(events.stop), "synchronize compact interval");
                    float milliseconds = 0;
                    check_cuda(cudaEventElapsedTime(&milliseconds, events.start, events.stop),
                               "elapsed compact interval");
                    *timed_seconds = static_cast<double>(milliseconds) / 1000.0;
                }
                verify_packed("post-interval compact noisy A");
            }
            // Force a repeated logical row even when this seed has no collisions.
            assign(prepared.mutation_rows.back(), slots);
            verify("remapped compact noisy A");
            map.slot[rows - 1] = slots + 1;
            for (const bool packed_output : {false, true})
                if (launch(packed_output) != cudaErrorInvalidValue)
                    throw std::runtime_error("compact fuse did not reject slot 65");
        }
    }
    if (compared != 8 * static_cast<int>(count))
        throw std::runtime_error("incomplete compact output comparisons");
    return compared;
}

double cpu_fuse_seconds(const neuro::pearl::PreparedInput& prepared) {
    std::vector<std::uint32_t> pairs(static_cast<std::size_t>(neuro::fullk::inner) * 2);
    std::vector<std::int8_t> noisy(prepared.noisy.a.size());
    std::vector<std::int8_t> uniform(neuro::fullk::rank);
    std::vector<std::int8_t> scratch(neuro::fullk::inner);
    const auto started = std::chrono::steady_clock::now();
    for (int repeat = 0; repeat < 64; ++repeat) {
        pearl_build_perm_pairs_a(prepared.a_noise_seed.data(), neuro::fullk::inner, neuro::fullk::rank,
                                 pairs.data());
        for (int row = 0; row < prepared.noisy.shape.rows; ++row) {
            const auto offset = static_cast<std::size_t>(row) * neuro::fullk::inner;
            pearl_fuse_noise_row_a_buf(row, neuro::fullk::inner, neuro::fullk::rank, prepared.a_noise_seed.data(),
                                       pairs.data(), prepared.signal_a.data() + offset, noisy.data() + offset,
                                       uniform.data(), scratch.data());
        }
    }
    return std::chrono::duration<double>(std::chrono::steady_clock::now() - started).count();
}

double gpu_fuse_seconds(const neuro::pearl::PreparedInput& prepared, std::int8_t* signal, std::int8_t* noisy,
                        std::uint32_t* pairs, std::int8_t* uniform) {
    EventPair events;
    check_cuda(cudaEventCreate(&events.start), "cudaEventCreate");
    check_cuda(cudaEventCreate(&events.stop), "cudaEventCreate");
    check_cuda(cudaEventRecord(events.start), "record start");
    for (int repeat = 0; repeat < 64; ++repeat) {
        check_cuda(launch_fuse_noisy_a(signal, prepared.a_noise_seed.data(), PEARL_SEED_LABEL_A,
                                       prepared.noisy.shape.rows, neuro::fullk::inner, neuro::fullk::rank, pairs,
                                       uniform, noisy, nullptr),
                   "timed fuse");
    }
    check_cuda(cudaEventRecord(events.stop), "record stop");
    check_cuda(cudaEventSynchronize(events.stop), "synchronize interval");
    float milliseconds = 0;
    check_cuda(cudaEventElapsedTime(&milliseconds, events.start, events.stop), "elapsed");
    return static_cast<double>(milliseconds) / 1000.0;
}

}  // namespace

int main(int argc, char** argv) {
    try {
        bool timing = false, tall = false, compact = false, time_compact = false;
        for (int i = 1; i < argc; ++i) {
            const std::string arg = argv[i];
            if (arg == "--time") timing = true;
            else if (arg == "--time-compact") time_compact = true;
            else if (arg == "--tall") tall = true;
            else if (arg == "--compact") compact = true;
            else if (arg == "--device" && i + 1 < argc) ++i;
            else throw std::invalid_argument(
                "usage: neuro_noise_probe [--device N] [--time] [--time-compact] [--tall] [--compact]");
        }
        int device = 0;
        for (int i = 1; i < argc; ++i) {
            if (std::string(argv[i]) == "--device" && i + 1 < argc) device = std::stoi(argv[++i]);
        }
        if (timing && time_compact)
            throw std::invalid_argument("--time and --time-compact are mutually exclusive");
        if (time_compact) compact = true;
        check_cuda(cudaSetDevice(device), "cudaSetDevice");
        cudaDeviceProp properties{};
        check_cuda(cudaGetDeviceProperties(&properties, device), "cudaGetDeviceProperties");
        if (properties.major != 12 || properties.minor != 0)
            throw std::runtime_error("noise fuse probe expects SM120");
        double compact_seconds = 0.0;
        const int compared = check_shape(device, 128, 128, 0) + check_shape(device, 1024, 1024, 0) +
                             check_shape(device, 1024, 1024, 7) +
                             (tall ? check_shape(device, 8192, 8192, 63, true) : 0) +
                             (compact ? check_compact(time_compact ? &compact_seconds : nullptr) : 0);
        if (time_compact) {
            if (!(compact_seconds > 0) || !std::isfinite(compact_seconds))
                throw std::runtime_error("invalid compact CUDA event interval");
            std::cout << "{\"schema\":\"neuro.noise_fuse_probe.v1\",\"status\":\"PASS\",\"exact\":true,"
                      << "\"compared\":" << compared
                      << ",\"mode\":\"time-compact\","
                      << "\"workload\":\"resident packed_output 1536x5120 attempt 7 normal map\","
                      << "\"timer\":\"cuda_events\","
                      << "\"timed_fuse_calls\":" << compact_repeats << ','
                      << "\"post_interval_verified\":true,"
                      << "\"post_interval_a_bytes\":" << 1536 * neuro::fullk::inner << ','
                      << "\"warmup_fuse_calls\":1,"
                      << "\"units\":\"seconds\","
                      << "\"elapsed_seconds\":" << compact_seconds
                      << ",\"gpu_execution_observed\":true,\"mining_evidence\":false,\"hashrate\":null,"
                      << "\"live_pool\":false}\n";
            return 0;
        }
        if (!timing) {
            std::cout << "{\"schema\":\"neuro.noise_fuse_probe.v1\",\"status\":\"PASS\",\"exact\":true,"
                      << "\"compared\":" << compared
                      << ",\"gpu_execution_observed\":true,\"mining_evidence\":false,\"hashrate\":null,"
                      << "\"live_pool\":false}\n";
            return 0;
        }
        const auto prepared = prepare(1024, 1024, 7);
        const std::size_t a_count = prepared.noisy.a.size();
        auto* signal = device_alloc<std::int8_t>(a_count);
        auto* noisy = device_alloc<std::int8_t>(a_count);
        auto* pairs = device_alloc<std::uint32_t>(static_cast<std::size_t>(neuro::fullk::inner) * 2);
        auto* uniform = device_alloc<std::int8_t>(static_cast<std::size_t>(prepared.noisy.shape.rows) *
                                                  neuro::fullk::rank);
        check_cuda(cudaMemcpy(signal, prepared.signal_a.data(), a_count, cudaMemcpyHostToDevice), "time upload");
        const double warmup = gpu_fuse_seconds(prepared, signal, noisy, pairs, uniform);
        const double cpu0 = cpu_fuse_seconds(prepared);
        const double gpu0 = gpu_fuse_seconds(prepared, signal, noisy, pairs, uniform);
        const double cpu1 = cpu_fuse_seconds(prepared);
        const double gpu1 = gpu_fuse_seconds(prepared, signal, noisy, pairs, uniform);
        const double cpu2 = cpu_fuse_seconds(prepared);
        const double gpu2 = gpu_fuse_seconds(prepared, signal, noisy, pairs, uniform);
        std::cout << "{\"schema\":\"neuro.noise_fuse_probe.v1\",\"status\":\"PASS\",\"exact\":true,"
                  << "\"compared\":" << compared
                  << ",\"workload\":\"1024x1024 A-noise fuse x64\","
                  << "\"cpu_samples\":[" << cpu0 << ',' << cpu1 << ',' << cpu2 << "],"
                  << "\"gpu_samples\":[" << gpu0 << ',' << gpu1 << ',' << gpu2 << "],"
                  << "\"gpu_warmup\":" << warmup
                  << ",\"interval\":\"cuda_events_around_64_resident_fuse_launches\","
                  << "\"gpu_execution_observed\":true,\"mining_evidence\":false,\"hashrate\":null,"
                  << "\"live_pool\":false}\n";
        cudaFree(signal);
        cudaFree(noisy);
        cudaFree(pairs);
        cudaFree(uniform);
        return 0;
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
