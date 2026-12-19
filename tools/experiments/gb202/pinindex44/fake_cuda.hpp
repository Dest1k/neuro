// SPDX-License-Identifier: MIT
#pragma once
// Linux CPU check. Link the actual mining_cuda host object with delayed copies.
// The placeholders below do no CUDA arithmetic and measure no timings.
#include "neuro/attempt_profile.hpp"
#include "neuro/compute_suspend.hpp"
#include "neuro/fullk_cuda.cuh"
#include "neuro/mining_cuda.hpp"
#include "neuro/mining_job.hpp"
#include "noise_fuse.cuh"
#include <cassert>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <stdexcept>
#include <utility>
#ifdef NDEBUG
#error "Run with assertions enabled"
#endif

namespace h = neuro::host;
namespace f = neuro::fullk;
constexpr f::Shape shape{1536, 5120};
constexpr auto offset = h::batch_capacity(shape) * f::inner;
constexpr unsigned miss = 0xffffffffu;
static unsigned result = miss, allocations, frees, launches, syncs;
static char* staging;
static void* pending;
static bool expect_slot, fail_alloc, fail_copy, fail_sync;

extern "C" {
cudaError_t __wrap_cudaSetDevice(int) { return cudaSuccess; }
cudaError_t __wrap_cudaGetDeviceProperties(cudaDeviceProp* p, int) {
    p->major = 12; p->minor = 0; p->warpSize = 32;
    return cudaSuccess;
}
cudaError_t __wrap_cudaStreamCreateWithFlags(cudaStream_t* s, unsigned) {
    *s = reinterpret_cast<cudaStream_t>(&syncs);
    return cudaSuccess;
}
cudaError_t __wrap_cudaMalloc(void** p, std::size_t n) {
    *p = std::malloc(n);
    return *p ? cudaSuccess : cudaErrorMemoryAllocation;
}
cudaError_t __wrap_cudaFree(void* p) { std::free(p); return cudaSuccess; }
cudaError_t __wrap_cudaMallocHost(void** p, std::size_t n) {
    assert(!staging && n == offset + h::batch_capacity(shape) * sizeof(unsigned));
    if (std::exchange(fail_alloc, false)) return cudaErrorMemoryAllocation;
    ++allocations;
    *p = staging = static_cast<char*>(std::calloc(n, 1));
    assert(staging);
    return cudaSuccess;
}
cudaError_t __wrap_cudaFreeHost(void* p) {
    assert(p == staging && !pending);
    std::free(p);
    staging = nullptr;
    ++frees;
    return cudaSuccess;
}
cudaError_t __wrap_cudaMemsetAsync(void*, int, std::size_t, cudaStream_t) { return cudaSuccess; }
cudaError_t __wrap_cudaMemcpyAsync(void* dst, const void*, std::size_t n, cudaMemcpyKind kind, cudaStream_t) {
    if (kind == cudaMemcpyHostToDevice) return cudaSuccess;
    assert(kind == cudaMemcpyDeviceToHost && n == sizeof(result) && !pending);
    assert(expect_slot == (staging && dst == staging + offset));
    if (std::exchange(fail_copy, false)) return cudaErrorInvalidValue;
    pending = dst;
    return cudaSuccess;
}
cudaError_t __wrap_cudaStreamSynchronize(cudaStream_t) {
    ++syncs;
    if (std::exchange(fail_sync, false)) return cudaErrorUnknown;
    if (pending) std::memcpy(std::exchange(pending, nullptr), &result, sizeof(result));
    return cudaSuccess;
}
cudaError_t __wrap_cudaMemcpy2DAsync(void* dst, std::size_t pitch, const void*, std::size_t,
                                    std::size_t width, std::size_t rows, cudaMemcpyKind, cudaStream_t) {
    assert(!pending && width == pitch && pitch == sizeof(unsigned) && rows == f::milestones);
    std::memset(dst, 0x5a, pitch * rows);
    return cudaSuccess;
}
}
cudaError_t launch_fuse_noisy_a(const std::int8_t*, const std::uint8_t*, const std::uint8_t*, int,
                                 int, int, std::uint32_t*, std::int8_t*, std::int8_t*, cudaStream_t,
                                 const CompactRows*, bool, const JackpotScan*) { return cudaSuccess; }
cudaError_t launch_jackpot_scan(const std::uint32_t*, int, const std::uint8_t*, const std::uint8_t*,
                                unsigned*, cudaStream_t) { return cudaSuccess; }
cudaError_t f::launch_packed_fullk(const std::int8_t*, const std::int8_t*, std::uint32_t*,
                                  std::int32_t*, Shape, cudaStream_t) {
    ++launches;
    return cudaSuccess;
}
