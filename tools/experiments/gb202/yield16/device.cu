// SPDX-License-Identifier: MIT
#include "backend.hpp"
#include <charconv>
#include <cstdlib>
#include <cstring>
#include <cuda.h>
#include <cudaTypedefs.h>
#include <cuda_runtime.h>


// Observe native release_memory() return codes discarded by the production
// hook. Only this TU sees these overloads, and only the controller's fresh
// thread-local counters certify the suspension. No CUDA call is replaced.
namespace neuro::host {
namespace {
struct ReleaseStatus {
    unsigned selects{}, device_frees{}, host_frees{};
    cudaError_t first = cudaSuccess;
    cudaError_t record(cudaError_t result) noexcept {
        if (first == cudaSuccess) first = result;
        return result;
    }
};
thread_local ReleaseStatus observed;
cudaError_t cudaSetDevice(int ordinal) noexcept {
    ++observed.selects;
    return observed.record(::cudaSetDevice(ordinal));
}
cudaError_t cudaFree(void* ptr) noexcept {
    ++observed.device_frees;
    return observed.record(::cudaFree(ptr));
}
cudaError_t cudaFreeHost(void* ptr) noexcept {
    ++observed.host_frees;
    return observed.record(::cudaFreeHost(ptr));
}
} // namespace
} // namespace neuro::host

// No fork of the scanner. Access its private resident stream in this TU only.
#include "mining_cuda.cu"

namespace y16 {
namespace {
void checked(cudaError_t v) { require(v == cudaSuccess, cudaGetErrorString(v)); }

template<class Fn>
Fn driver(const char* name, unsigned version) {
    void* ptr = nullptr;
    cudaDriverEntryPointQueryResult result{};
    checked(cudaGetDriverEntryPointByVersion(name, &ptr, version, cudaEnableDefault, &result));
    require(result == cudaDriverEntryPointSuccess && ptr, "driver entry unavailable");
    return reinterpret_cast<Fn>(ptr);
}
} // namespace

void init() {
    const char* visible = std::getenv("CUDA_VISIBLE_DEVICES");
    require(visible && std::strlen(visible) == 40 && !std::strncmp(visible, "GPU-", 4),
            "expected one full GPU UUID");
    unsigned char uuid[16]{};
    const char* at = visible + 4;
    for (int i = 0; i < 16; ++i) {
        if (i == 4 || i == 6 || i == 8 || i == 10) require(*at++ == '-', "UUID format");
        auto parsed = std::from_chars(at, at + 2, uuid[i], 16);
        require(parsed.ec == std::errc{} && parsed.ptr == at + 2, "UUID format");
        at += 2;
    }
    int count = 0;
    checked(cudaGetDeviceCount(&count));
    require(count == 1, "expected exactly one visible device");
    cudaDeviceProp p{};
    checked(cudaGetDeviceProperties(&p, 0));
    require(p.major == 12 && p.minor == 0 && p.multiProcessorCount == 188, "unexpected GPU");
    require(std::memcmp(uuid, p.uuid.bytes, sizeof(uuid)) == 0, "UUID mismatch");
    checked(::cudaSetDevice(0));
}

void reclaim() { reclaim_idle_cuda_context(); }

bool outstanding() {
    const auto& item = neuro::host::cache().resident;
    require(item.device == 0 && item.stream, "missing stream");
    checked(cudaGetLastError());
    const auto state = cudaStreamQuery(item.stream);
    if (state == cudaErrorNotReady) {
        const auto last = cudaGetLastError();
        if (last != cudaErrorNotReady) checked(last);
        return true;
    }
    checked(state);
    return false;
}

void check_release() {
    const auto& status = neuro::host::observed;
    checked(status.first);
    checked(cudaGetLastError());
    require(status.selects == 1 && status.device_frees == 7 && status.host_frees == 1,
            "incomplete release hook");
}

Snapshot snapshot() {
    auto& c = neuro::host::cache();
    std::lock_guard<std::mutex> lock(c.mutex);
    const auto& r = c.resident;
    require(r.device == 0 && r.stream, "lost resident stream");
    checked(cudaStreamQuery(r.stream));
    int device = -1;
    checked(cudaStreamGetDevice(r.stream, &device));
    require(device == 0, "wrong stream device");
    unsigned long long stream_id = 0, context_id = 0;
    checked(cudaStreamGetId(r.stream, &stream_id));
    CUcontext current = nullptr, owner = nullptr;
    static const auto get_current = driver<PFN_cuCtxGetCurrent_v4000>("cuCtxGetCurrent", 4000);
    static const auto get_stream_ctx = driver<PFN_cuStreamGetCtx_v9020>("cuStreamGetCtx", 9020);
    static const auto get_id = driver<PFN_cuCtxGetId_v12000>("cuCtxGetId", 12000);
    require(get_current(&current) == CUDA_SUCCESS && current &&
            get_stream_ctx(r.stream, &owner) == CUDA_SUCCESS && owner == current &&
            get_id(owner, &context_id) == CUDA_SUCCESS, "stream context unavailable");
    std::size_t avail = 0, total = 0;
    checked(cudaMemGetInfo(&avail, &total));
    const bool full = r.rows == 1536 && r.cols == 5120 && r.sparse && r.a && r.bt &&
                      r.signal && r.uniform && r.transcript && r.pairs && r.jackpot && r.staging && !r.final_c;
    const bool empty = !r.rows && !r.cols && !r.a && !r.bt && !r.signal && !r.uniform &&
                       !r.pairs && !r.jackpot && !r.staging && !r.transcript && !r.final_c;
    require(full || empty, "partial buffer state");
    return {context_id, stream_id, avail, total, full};
}

std::vector<int> scan(std::uint32_t count, const NextPanel& next) {
    return scan_cuda_batch(count, next, 0);
}
} // namespace y16
