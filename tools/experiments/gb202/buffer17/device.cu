// SPDX-License-Identifier: MIT
#include "timing.hpp"
#include <cuda_runtime.h>

// This TU alone sees these overloads, just like YIELD16's free observers.
// Record host call duration, including any waits inside the runtime.
namespace neuro::host {
namespace {
cudaError_t cudaMalloc(void** ptr, std::size_t bytes) noexcept {
    auto* a = y16::recording;
    if (!a) return ::cudaMalloc(ptr, bytes);
    const auto t = y16::now();
    const auto rc = ::cudaMalloc(ptr, bytes);
    a->device_alloc_ns += y16::now() - t;
    ++a->device_allocs;
    return rc;
}
cudaError_t cudaMallocHost(void** ptr, std::size_t bytes) noexcept {
    auto* a = y16::recording;
    if (!a) return ::cudaMallocHost(ptr, bytes);
    const auto t = y16::now();
    const auto rc = ::cudaMallocHost(ptr, bytes);
    a->host_alloc_ns += y16::now() - t;
    ++a->host_allocs;
    return rc;
}
// Retaining allocations may also avoid a re-upload. Measure the host-side
// enqueue calls separately. Do not force completion or time the device here.
template<class Dst, class Src>
cudaError_t cudaMemcpyAsync(Dst* dst, const Src* src, std::size_t bytes,
                            cudaMemcpyKind kind, cudaStream_t stream) noexcept {
    auto* a = y16::recording;
    if (!a || kind != cudaMemcpyHostToDevice)
        return ::cudaMemcpyAsync(dst, src, bytes, kind, stream);
    const auto t = y16::now();
    const auto rc = ::cudaMemcpyAsync(dst, src, bytes, kind, stream);
    a->upload_ns += y16::now() - t;
    a->upload_bytes += bytes;
    return rc;
}
} // namespace
} // namespace neuro::host

#include "../yield16/device.cu"

namespace y16 {
void check_kept() {
    // Fresh control thread. Check the real hook counters without initializing
    // CUDA on this thread. snapshot() also checks the actual resident buffers.
    const auto& s = neuro::host::observed;
    require(!s.selects && !s.device_frees && !s.host_frees, "unexpected release");
}
} // namespace y16
