// SPDX-License-Identifier: MIT
// Exact GPU A-noise fuse against the pinned donor, plus a resident kernel interval.
// Not a hashrate and not a pool share.
#include "noise_fuse.cuh"
#include "neuro/fullk_cuda.cuh"
#include "neuro/pearl_input.hpp"

#include <cp_noise.h>
#include <cuda_runtime.h>

#include <chrono>
#include <cstdint>
#include <iostream>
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
    cudaEvent_t start{};
    cudaEvent_t stop{};
    check_cuda(cudaEventCreate(&start), "cudaEventCreate");
    check_cuda(cudaEventCreate(&stop), "cudaEventCreate");
    check_cuda(cudaEventRecord(start), "record start");
    for (int repeat = 0; repeat < 64; ++repeat) {
        check_cuda(launch_fuse_noisy_a(signal, prepared.a_noise_seed.data(), PEARL_SEED_LABEL_A,
                                       prepared.noisy.shape.rows, neuro::fullk::inner, neuro::fullk::rank, pairs,
                                       uniform, noisy, nullptr),
                   "timed fuse");
    }
    check_cuda(cudaEventRecord(stop), "record stop");
    check_cuda(cudaEventSynchronize(stop), "synchronize interval");
    float milliseconds = 0;
    check_cuda(cudaEventElapsedTime(&milliseconds, start, stop), "elapsed");
    cudaEventDestroy(start);
    cudaEventDestroy(stop);
    return static_cast<double>(milliseconds) / 1000.0;
}

}  // namespace

int main(int argc, char** argv) {
    try {
        bool timing = false, tall = false;
        for (int i = 1; i < argc; ++i) {
            const std::string arg = argv[i];
            if (arg == "--time") timing = true;
            else if (arg == "--tall") tall = true;
            else if (arg == "--device" && i + 1 < argc) ++i;
            else throw std::invalid_argument("usage: neuro_noise_probe [--device N] [--time] [--tall]");
        }
        int device = 0;
        for (int i = 1; i < argc; ++i) {
            if (std::string(argv[i]) == "--device" && i + 1 < argc) device = std::stoi(argv[++i]);
        }
        check_cuda(cudaSetDevice(device), "cudaSetDevice");
        cudaDeviceProp properties{};
        check_cuda(cudaGetDeviceProperties(&properties, device), "cudaGetDeviceProperties");
        if (properties.major != 12 || properties.minor != 0)
            throw std::runtime_error("noise fuse probe expects SM120");
        const int compared = check_shape(device, 128, 128, 0) + check_shape(device, 1024, 1024, 0) +
                             check_shape(device, 1024, 1024, 7) +
                             (tall ? check_shape(device, 8192, 8192, 63, true) : 0);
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
