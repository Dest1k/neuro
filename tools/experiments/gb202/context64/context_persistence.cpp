// SPDX-License-Identifier: MIT
// Build with compute_suspend.cpp only. No CUDA runtime or device is used.
#include <cuda_runtime.h>
#include <cassert>
#include <cstdint>
#include <cstdlib>
#include <iostream>
#include <map>
#include <stdexcept>

#ifdef NDEBUG
#error Assertions must be enabled
#endif

namespace fake {
std::map<void*, std::size_t> live;
unsigned frees = 0, host_frees = 0, streams = 0, creates = 0, resets = 0;
bool fail_next_free = false;
cudaError_t first_error = cudaSuccess;

cudaError_t observe(cudaError_t status) {
    if (first_error == cudaSuccess) first_error = status;
    return status;
}

bool released_cleanly() {
    return first_error == cudaSuccess && live.empty();
}

cudaError_t allocate(void** pointer, std::size_t bytes) {
    if (posix_memalign(pointer, 256, bytes) != 0) return cudaErrorMemoryAllocation;
    assert(live.emplace(*pointer, bytes).second);
    return cudaSuccess;
}

cudaError_t dispose(void* pointer) {
    assert(live.erase(pointer) == 1);
    ++frees;
    std::free(pointer);
    // Keep allocation counts identical to success, but report a CUDA error.
    if (fail_next_free) {
        fail_next_free = false;
        return cudaErrorUnknown;
    }
    return cudaSuccess;
}

cudaError_t create(cudaStream_t* stream, unsigned) {
    assert(streams++ == 0);
    ++creates;
    *stream = reinterpret_cast<cudaStream_t>(&streams);
    return cudaSuccess;
}

cudaError_t destroy(cudaStream_t stream) {
    assert(stream != nullptr && streams-- == 1);
    return cudaSuccess;
}
}  // namespace fake

#define cudaMalloc fake::allocate
#define cudaFree(pointer) fake::observe(fake::dispose(pointer))
#define cudaFreeHost(pointer) fake::observe((++fake::host_frees, cudaSuccess))
#define cudaStreamCreateWithFlags fake::create
#define cudaStreamDestroy fake::destroy
#define cudaDeviceReset() (++fake::resets, cudaSuccess)
#define cudaGetErrorString(x) "simulated CUDA error"
#define cudaSetDevice(device) fake::observe(cudaSuccess)
#include "mining_cuda.cu"

namespace neuro::host {
namespace {
void prepare(int device = 0) {
    const fullk::Shape shape{1536, 5120};
    ensure_resident(cache().resident, device, shape, shape.rows * fullk::inner,
                    shape.cols * fullk::inner, fullk::transcript_words(shape), 0, true);
}

void exercise() {
    using namespace fake;
    auto& resident = cache().resident;
    prepare();
    const auto initial_stream = resident.stream;
    assert(creates == 1 && streams == 1 && resets == 0 && live.size() == 7);
    prepare();
    assert(creates == 1 && frees == 0 && resident.stream == initial_stream);

    resident.signal_stamp = resident.bt_stamp = 1;
    std::int8_t host_byte = 0;
    resident.staging = &host_byte;
    suspend_compute(true);
    assert(compute_suspended());
    assert(released_cleanly() && frees == 7 && host_frees == 1 && streams == 1);
    assert(resident.stream == initial_stream && creates == 1 && resets == 0);
    assert(!resident.a && !resident.jackpot && !resident.staging &&
           !resident.signal_stamp && !resident.bt_stamp);
    ComputeLease blocked(true);
    assert(!blocked);

    resume_compute();
    assert(!compute_suspended());
    prepare();
    assert(creates == 1 && streams == 1 && resets == 0 && live.size() == 7);
    assert(resident.stream == initial_stream);
    prepare();
    assert(frees == 7 && creates == 1);

    reclaim_idle_cuda_context();
    assert(live.empty() && streams == 0 && resets == 1);
    const auto after_reset_creates = creates;
    reclaim_idle_cuda_context();
    assert(creates == after_reset_creates && resets == 1);

    prepare();
    assert(creates == after_reset_creates + 1 && streams == 1 && resets == 1);
    assert(resident.stream == initial_stream);
    assert(creates != 1 && "pointer reuse is not context preservation");
    assert(first_error == cudaSuccess);

    // The production hook returns void and clears pointers even on error.
    // Observe the API result independently before acknowledging any release.
    const auto before = frees;
    resident.staging = &host_byte;
    fail_next_free = true;
    suspend_compute(true);
    assert(compute_suspended() && !resident.a && !resident.staging && live.empty());
    assert(frees == before + 7 && host_frees == 2 && streams == 1 && resets == 1);
    assert(!released_cleanly() && first_error == cudaErrorUnknown);
    // Cleanup only. Do not resume a failed worker.
    reclaim_idle_cuda_context();
    assert(resets == 2 && streams == 0 && live.empty());

    std::cout << "{\"schema\":\"context64.persistence.v1\",\"status\":\"PASS\","
                 "\"pause_resume_creates\":1,\"reset_recreate_creates\":"
              << creates << ",\"resets\":" << resets
              << ",\"free_error_rejected\":true,\"gpu_execution_observed\":false}\n";
}
}  // namespace
}  // namespace neuro::host

int main() { neuro::host::exercise(); }
