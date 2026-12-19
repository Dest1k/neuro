// SPDX-License-Identifier: MIT
// Build this file alone with compute_suspend.cpp. No CUDA runtime or device.
#include <cuda_runtime.h>
#include <cassert>
#include <cstdint>
#include <cstdlib>
#include <iostream>
#include <map>
#include <stdexcept>
#include <vector>

#ifdef NDEBUG
#error Assertions must be enabled
#endif
namespace fake {
std::map<void*, std::size_t> live;
std::vector<std::size_t> requests;
unsigned frees, host_frees, streams, resets;
bool oom, free_error;
cudaError_t allocate(void** p, std::size_t n) {
    requests.push_back(n);
    if (oom) return cudaErrorMemoryAllocation;
    assert(posix_memalign(p, 256, n) == 0);
    assert(live.emplace(*p, n).second);
    return cudaSuccess;
}
cudaError_t dispose(void* p) {
    assert(live.erase(p) == 1);  // rejects interior pointers and double frees
    ++frees;
    std::free(p);
    return free_error ? cudaErrorUnknown : cudaSuccess;
}
cudaError_t create(cudaStream_t* s, unsigned) {
    assert(streams++ == 0);
    *s = reinterpret_cast<cudaStream_t>(&streams);
    return cudaSuccess;
}
cudaError_t destroy(cudaStream_t s) {
    assert(s && streams-- == 1);
    return cudaSuccess;
}
}  // namespace fake
#define cudaMalloc fake::allocate
#define cudaFree fake::dispose
#define cudaFreeHost(p) (++fake::host_frees, cudaSuccess)
#define cudaStreamCreateWithFlags fake::create
#define cudaStreamDestroy fake::destroy
#define cudaDeviceReset() (++fake::resets, cudaSuccess)
#define cudaGetErrorString(x) "simulated CUDA error"
#define cudaSetDevice(device) cudaSuccess
#include "mining_cuda.cu"

namespace neuro::host {
void exercise() {
    using namespace fake;
    auto& r = cache().resident;
    const fullk::Shape shape{1536, 5120};
    constexpr unsigned count = NEURO_ARENA82 ? 1 : 7;
    const auto prepare = [&](int device, bool sparse, std::size_t final_count = 0) {
        ensure_resident(r, device, shape, shape.rows * fullk::inner,
                        shape.cols * fullk::inner, fullk::transcript_words(shape),
                        final_count, sparse);
    };
    prepare(0, true);
    assert(live.size() == count && requests.size() == count);
    void* slots[] = {r.a, r.bt, r.signal, r.uniform, r.pairs, r.transcript, r.jackpot};
    const std::size_t bytes[] = {6291456, 20971520, 262144, 196608, 32768, 7864320, 128};
    std::size_t offset = 0;
    for (unsigned i = 0; i != 7; ++i) {
        assert(reinterpret_cast<std::uintptr_t>(slots[i]) % 256 == 0);
#if NEURO_ARENA82
        assert(slots[i] == r.arena + offset && offset + bytes[i] <= live.at(r.arena));
#else
        assert(live.at(slots[i]) == bytes[i]);
#endif
        offset += bytes[i];
    }
    assert(offset == 35618944);
#if NEURO_ARENA82
    assert(requests[0] == offset);
#endif
    prepare(0, true);
    assert(requests.size() == count && frees == 0);
    r.signal_stamp = r.bt_stamp = 1;
    std::int8_t host_byte{};
    r.staging = &host_byte;
    release_for_suspend();
    assert(live.empty() && frees == count && streams == 1 && host_frees == 1);
    assert(!r.signal_stamp && !r.bt_stamp && !r.staging && !r.a && !r.jackpot);
    prepare(0, true);
    prepare(1, true);
    assert(frees == 2 * count && live.size() == count);
    prepare(1, false);
    assert(frees == 3 * count && live.size() == 7);
    prepare(1, true, 16);
    assert(live.size() == 8 && r.final_c);
    assert(release(r) == cudaSuccess && live.empty() && streams == 0);
    oom = true;
    try { prepare(0, true); assert(false); } catch (const std::runtime_error&) {}
    assert(live.empty() && !streams && r.device == -1);
    reclaim_idle_cuda_context();
    assert(resets == 0);  // no recorded device after failed allocation
    oom = false;
    prepare(0, true);
    free_error = true;
    try { reclaim_idle_cuda_context(); assert(false); } catch (const std::runtime_error&) {}
    assert(resets == 1 && live.empty() && !streams);
    free_error = false;
    prepare(0, true);
    reclaim_idle_cuda_context();
    assert(resets == 2 && live.empty() && !streams);
    std::cout << "PASS CPU allocation model, device blocks " << count
              << ", payload " << offset << " bytes\n";
}
}  // namespace neuro::host
int main() { neuro::host::exercise(); }
