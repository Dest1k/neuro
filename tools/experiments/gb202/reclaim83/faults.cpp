// SPDX-License-Identifier: MIT
// Observe library calls, never attach to a GPU. Each scenario runs in its own process.
#include <cuda_runtime.h>
#include <cassert>
#include <iostream>
#include <stdexcept>
#include <string>
#include <vector>
#ifdef NDEBUG
#error Enable assertions
#endif
namespace sim {
int selected = -1, frees = 0, bytes_used = 0;
unsigned char tokens[64]{};
std::vector<int> resets;
bool bad_set, bad_stream, bad_properties, bad_alloc, bad_reset;
cudaError_t select(int d) {
    if (bad_set) return cudaErrorInvalidDevice;
    selected = d;
    return cudaSuccess;
}
cudaError_t properties(cudaDeviceProp* p, int d) {
    assert(d == selected);
    if (bad_properties) return cudaErrorUnknown;
    p->major = 12; p->minor = 0; p->warpSize = 32;
    return cudaSuccess;
}
cudaError_t allocate(void** ptr, std::size_t) {
    if (bad_alloc) return cudaErrorMemoryAllocation;
    assert(bytes_used < 64);
    *ptr = &tokens[bytes_used++];
    return cudaSuccess;
}
cudaError_t create(cudaStream_t* s, unsigned) {
    if (bad_stream) return cudaErrorUnknown;
    *s = reinterpret_cast<cudaStream_t>(tokens);
    return cudaSuccess;
}
cudaError_t reset() {
    resets.push_back(selected);
    return bad_reset ? cudaErrorUnknown : cudaSuccess;
}
}  // namespace sim
#undef cudaGetDeviceProperties
#define cudaGetDeviceProperties sim::properties
#define cudaSetDevice sim::select
#define cudaDeviceReset sim::reset
#define cudaStreamCreateWithFlags sim::create
#define cudaStreamDestroy(s) cudaSuccess
#define cudaMalloc sim::allocate
#define cudaFree(p) (++sim::frees, cudaSuccess)
#define cudaFreeHost(p) cudaSuccess
#define cudaGetErrorString(x) "simulated"
#include "mining_cuda.cu"

namespace neuro::host {
template<class F> bool throws_error(F call) {
    try { call(); return false; }
    catch (const std::runtime_error&) { return true; }
}
void prepare(int device) {
    ComputeLease lease;
    std::lock_guard<std::mutex> lock(cache().mutex);
    select_device(device);
    const fullk::Shape s{1536, 5120};
    ensure_resident(cache().resident, device, s, s.rows * fullk::inner, s.cols * fullk::inner,
                    fullk::transcript_words(s), 0, true);
}
void exercise(const std::string& scenario) {
    using namespace sim;
    constexpr bool patch = NEURO_RECLAIM83 == 1;
    if (scenario == "properties") {
        bad_properties = true;
        assert(throws_error([] { prepare(1); }));
        assert(selected == 1);
        reclaim_idle_cuda_context();
        assert(resets.empty());
    } else if (scenario == "allocation") {
        bad_alloc = true;
        assert(throws_error([] { prepare(0); }));
        reclaim_idle_cuda_context();
        assert(resets == (patch ? std::vector<int>{0} : std::vector<int>{}));
    } else {
        prepare(0);
        if (scenario == "switch") {
            bad_stream = true;
            assert(throws_error([] { prepare(1); }));
            assert(selected == 1 && cache().checked_device == 1);
            assert(cache().resident.device == (patch ? 0 : -1));
            reclaim_idle_cuda_context();
            assert(resets == (patch ? std::vector<int>{0} : std::vector<int>{}));
            assert(cache().checked_device == (patch ? -1 : 1));
        } else if (scenario == "suspend") {
            bad_set = true;
            suspend_compute(true);
            assert(frees == 7);
            resume_compute();
            bad_set = false;
            assert(throws_error([] { prepare(0); }) == patch);
        } else if (scenario == "reset") {
            bad_reset = true;
            assert(throws_error(reclaim_idle_cuda_context));
            bad_reset = false;
            // Direct second call deliberately goes beyond the fatal managed path.
            assert(throws_error(reclaim_idle_cuda_context) == patch);
            reclaim_idle_cuda_context();
            assert(resets == (patch ? std::vector<int>{0, 0} : std::vector<int>{0}));
            assert(frees == 7);
        } else {
            assert(scenario == "normal");
            reclaim_idle_cuda_context();
            assert(resets == std::vector<int>{0} && frees == 7);
        }
    }
    std::cout << scenario << " patch=" << patch << " frees=" << frees << " resets=";
    if (resets.empty()) std::cout << "none";
    for (int d : resets) std::cout << d << ' ';
    std::cout << " checked=" << cache().checked_device << '\n';
}
}
int main(int argc, char** argv) {
    assert(argc == 2);
    neuro::host::exercise(argv[1]);
}
