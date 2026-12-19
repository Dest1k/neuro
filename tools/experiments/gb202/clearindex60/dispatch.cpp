// SPDX-License-Identifier: MIT
// Intercept the CUDA 13 host stubs in the compiled noise object. No GPU work.
#include "noise_fuse.cuh"
#include <cassert>
#include <cstdio>
#include <utility>
#ifdef NDEBUG
#error Run with assertions enabled
#endif

namespace {
dim3 grid, block;
unsigned calls, fail_at, index_word;
cudaStream_t stream = reinterpret_cast<cudaStream_t>(&calls);
cudaKernel_t ordinary, apply;
cudaError_t status;
bool custom, pushed;
}

extern "C" {
unsigned __wrap___cudaPushCallConfiguration(dim3 g, dim3 b, size_t n, cudaStream_t s) {
    assert(!pushed && s == stream && n == 0);
    pushed = true;
    grid = g;
    block = b;
    return 0;
}
cudaError_t __wrap___cudaPopCallConfiguration(dim3* g, dim3* b, size_t* n, void* s) {
    assert(pushed);
    pushed = false;
    *g = grid;
    *b = block;
    *n = 0;
    *static_cast<cudaStream_t*>(s) = stream;
    return cudaSuccess;
}
cudaError_t __wrap___cudaGetKernel(cudaKernel_t* handle, const void* fn) {
    *handle = reinterpret_cast<cudaKernel_t>(const_cast<void*>(fn));
    return cudaSuccess;
}
cudaError_t __wrap___cudaLaunchKernel(cudaKernel_t fn, dim3 g, dim3 b, void** args,
                                     size_t n, cudaStream_t s) {
    assert(fn && !pushed && s == stream && n == 0 && g.z == 1 && b.y == 1 && b.z == 1);
    if (++calls == 1) {
        assert(g.x == 96 && g.y == 1 && b.x == 64);
        if (!custom) ordinary = fn;
        else {
            assert(ordinary && fn != ordinary);
            assert(*static_cast<unsigned**>(args[5]) == &index_word);
        }
    } else {
        assert(calls == 2 && g.x == 4 && g.y == 384 && b.x == 256);
        if (!custom) apply = fn;
        else assert(apply && fn == apply);
    }
    status = calls == fail_at ? cudaErrorInvalidConfiguration : cudaSuccess;
    return status;
}
cudaError_t __wrap_cudaGetLastError() { return std::exchange(status, cudaSuccess); }
}

int main() {
    alignas(16) std::int8_t signal[4]{}, noisy[4]{}, uniform[4]{};
    alignas(16) std::uint32_t pairs[4]{};
    std::uint8_t key[32]{}, label[32]{};
    CompactRows map{};
    assert(launch_fuse_noisy_a(signal, key, label, 1536, 4096, 128, pairs, uniform, noisy,
                               stream, &map, true) == cudaSuccess && calls == 2);
    calls = 0;
    custom = true;
    auto run = [&](int rows, CompactRows* packed, unsigned* winner) {
        return launch_fuse_noisy_a_with_index_clear(signal, key, label, rows, 4096, 128, pairs,
                                                    uniform, noisy, stream, packed, winner);
    };
    assert(run(1536, &map, nullptr) == cudaErrorInvalidValue);
    assert(run(1536, nullptr, &index_word) == cudaErrorInvalidValue);
    assert(run(1532, &map, &index_word) == cudaErrorInvalidValue);
    map.slot[1535] = 65;
    assert(run(1536, &map, &index_word) == cudaErrorInvalidValue);
    assert(!calls && !pushed);
    map.slot[1535] = 64;
    for (fail_at = 0; fail_at <= 2; ++fail_at) {
        calls = 0;
        const auto rc = run(1536, &map, &index_word);
        assert(rc == (fail_at ? cudaErrorInvalidConfiguration : cudaSuccess));
        assert(calls == (fail_at == 1 ? 1u : 2u) && !pushed);
    }
    std::puts("PASS compiled uniform dispatch, CUDA 13 host stubs only");
}
