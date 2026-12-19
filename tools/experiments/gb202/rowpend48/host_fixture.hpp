// SPDX-License-Identifier: MIT
#pragma once
// One test translation unit per executable.
#include "pending.hpp"
#include "../pinindex44/fake_cuda.hpp"
#include "../rowuse47/common.hpp"
#include <atomic>
#include <chrono>
#include <thread>

namespace p = neuro::pearl;
static unsigned created, recorded, destroyed;
static bool fail_record;
static bool dense;
cudaError_t f::launch_fullk(const std::int8_t*, const std::int8_t*, std::uint32_t*,
                            std::int32_t*, Shape, cudaStream_t) {
    assert(dense);
    return cudaSuccess;
}
static int handles[6];

extern "C" {
cudaError_t __wrap_cudaEventCreate(cudaEvent_t* out) {
    assert(created < 6);
    *out = reinterpret_cast<cudaEvent_t>(&handles[created++]);
    return cudaSuccess;
}
cudaError_t __wrap_cudaEventRecord(cudaEvent_t mark, cudaStream_t) {
    assert(recorded < created && mark == reinterpret_cast<cudaEvent_t>(&handles[recorded]));
    if (recorded == 4 && std::exchange(fail_record, false)) return cudaErrorUnknown;
    ++recorded;
    return cudaSuccess;
}
cudaError_t __wrap_cudaEventElapsedTime(float* out, cudaEvent_t, cudaEvent_t) {
    assert(!pending);
    *out = 0;
    return cudaSuccess;
}
cudaError_t __wrap_cudaEventDestroy(cudaEvent_t) {
    ++destroyed;
    return cudaSuccess;
}
}

inline f::Input panel(const p::PreparedInput& a) {
    auto x = a.noisy;
    x.device_jackpot = x.device_fuse_a = true;
    x.signal_a = a.signal_a;
    x.signal_stamp = a.signal_stamp;
    x.signal_attempt = a.signal_attempt;
    x.signal_rows = a.mutation_rows;
    x.changed_row = a.changed_row;
    x.a_noise_seed = a.a_noise_seed;
    return x;
}
