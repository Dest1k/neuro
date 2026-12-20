// SPDX-License-Identifier: MIT
// CUDA 13 host stubs only. No driver, runtime, device or actual kernel launch.
#include "noise_fuse.cuh"
#include <cassert>
#include <cstdio>
#include <cstring>
#include <utility>
#ifdef NDEBUG
#error Enable assertions for the dispatch test
#endif

namespace {
void* fat;
dim3 grid, block;
unsigned calls, fail_at, rejected;
bool pushed, custom;
cudaStream_t stream = reinterpret_cast<cudaStream_t>(&calls);
cudaKernel_t ordinary, apply;
cudaError_t status;
alignas(16) std::int8_t signal[64 * 4096], uniform[16], noisy[16], data[4097];
alignas(16) std::uint32_t pairs[16];
std::uint8_t key[32], label[32];
CompactRows map{};
int attempt, changed;

template<class T> T arg(void* p) {
    T value;
    std::memcpy(&value, p, sizeof(value));
    return value;
}

// Execute the actual store block on the host and verify all surrounding bytes.
void stores(const void* payload) {
    constexpr int signal_row_words = 1024, inner = 4096;
    struct { std::uint32_t words[signal_row_words]; } row;
    std::memcpy(&row, payload, sizeof(row));
    std::uint32_t storage[64 * signal_row_words + 2];
    auto* signal = reinterpret_cast<std::int8_t*>(storage + 1);
    std::memset(storage, 0xa5, sizeof(storage));
    for (int index = 0; index < 96 * 64; ++index) {
#include "store.inc"
    }
    const auto* bytes = reinterpret_cast<const unsigned char*>(storage);
    for (std::size_t i = 0; i < sizeof(storage); ++i) {
        const auto start = sizeof(std::uint32_t) + attempt * inner;
        const auto expected = i >= start && i < start + inner ?
            static_cast<unsigned char>(data[1 + i - start]) : 0xa5;
        assert(bytes[i] == expected);
    }
}
}

extern "C" {
void** __cudaRegisterFatBinary(void*) { return &fat; }
void __cudaRegisterFatBinaryEnd(void**) {}
void __cudaUnregisterFatBinary(void**) {}
void __cudaRegisterFunction(void**, const char*, char*, const char*, int, uint3*, uint3*, dim3*, dim3*, int*) {}
void __cudaRegisterVar(void**, char*, char*, const char*, int, size_t, int, int) {}
unsigned __cudaPushCallConfiguration(dim3 g, dim3 b, size_t n, cudaStream_t s) {
    assert(!pushed && s == stream && n == 0);
    pushed = true;
    grid = g;
    block = b;
    return 0;
}
cudaError_t __cudaPopCallConfiguration(dim3* g, dim3* b, size_t* n, void* s) {
    assert(pushed);
    pushed = false;
    *g = grid;
    *b = block;
    *n = 0;
    *static_cast<cudaStream_t*>(s) = stream;
    return cudaSuccess;
}
cudaError_t __cudaGetKernel(cudaKernel_t* handle, const void* fn) {
    *handle = reinterpret_cast<cudaKernel_t>(reinterpret_cast<std::uintptr_t>(fn));
    return cudaSuccess;
}
cudaError_t __cudaLaunchKernel(cudaKernel_t fn, dim3 g, dim3 b, void** a, size_t n, cudaStream_t s) {
    assert(fn && !pushed && s == stream && n == 0 && g.z == 1 && b.y == 1 && b.z == 1);
    if (++calls == 1) {
        assert(g.x == 96 && g.y == 1 && b.x == 64);
        assert(!std::memcmp(a[0], key, 32) &&
               !std::memcmp(static_cast<const char*>(a[0]) + 32, label, 32));
        assert(arg<int>(a[1]) == 1536 && arg<int>(a[2]) == 4096);
        assert(arg<void*>(a[3]) == uniform && arg<void*>(a[4]) == pairs);
        if (!custom) ordinary = fn;
        else {
            assert(ordinary && fn != ordinary && arg<void*>(a[5]) == signal);
            assert(arg<int>(a[6]) == attempt && !std::memcmp(a[7], data + 1, 4096));
            stores(a[7]);
        }
    } else {
        assert(calls == 2 && g.x == 4 && g.y == 384 && b.x == 256);
        assert(arg<int>(a[0]) == 1536 && arg<int>(a[1]) == 4096);
        assert(arg<void*>(a[2]) == signal && arg<void*>(a[3]) == pairs);
        assert(arg<void*>(a[4]) == uniform && arg<void*>(a[5]) == noisy);
        assert(!std::memcmp(a[6], &map, sizeof(map)));
        if (!custom) apply = fn;
        else assert(apply && fn == apply);
    }
    status = calls == fail_at ? cudaErrorInvalidConfiguration : cudaSuccess;
    return cudaSuccess;
}
cudaError_t cudaGetLastError() { return std::exchange(status, cudaSuccess); }
}

int main() {
    for (int i = 0; i < 32; ++i) { key[i] = i; label[i] = 100 + i; }
    map.slot[638] = 1;
    assert(launch_fuse_noisy_a(signal, key, label, 1536, 4096, 128, pairs, uniform, noisy,
                               stream, &map, true) == cudaSuccess && calls == 2);
    custom = true;
    auto run = [](unsigned bad = 0) {
        calls = 0;
        return launch_fuse_noisy_a_rowarg(
            bad == 1 ? nullptr : signal + (bad == 2), bad == 3 ? nullptr : key,
            bad == 4 ? nullptr : label, bad == 5 ? 1024 : 1536, bad == 6 ? 2048 : 4096,
            bad == 7 ? 64 : 128, bad == 8 ? nullptr : pairs + (bad == 9),
            bad == 10 ? nullptr : uniform + (bad == 11), bad == 12 ? nullptr : noisy + (bad == 13),
            stream, bad == 14 ? nullptr : &map, bad == 15 ? nullptr : data + 1,
            bad == 16 ? 0 : bad == 17 ? 4095 : bad == 18 ? 4097 : 4096,
            bad == 19 ? 0 : bad == 20 ? 64 : bad == 21 ? -1 : attempt,
            bad == 22 ? -1 : bad == 23 ? 1536 : changed);
    };
    for (attempt = 1; attempt <= 63; ++attempt) {
        changed = attempt == 45 ? 638 : attempt * 19;
        map.slot[changed] = attempt + 1;
        for (int i = 1; i <= 4096; ++i) data[i] = static_cast<std::int8_t>(i * 13 + (i >> 7) + attempt);
        assert(run() == cudaSuccess && calls == 2);
    }
    --attempt;
    for (fail_at = 1; fail_at <= 2; ++fail_at)
        assert(run() == cudaErrorInvalidConfiguration && calls == fail_at);
    fail_at = 0;
    auto reject = [&](unsigned bad) {
        assert(run(bad) == cudaErrorInvalidValue && !calls && !pushed);
        ++rejected;
    };
    for (unsigned i = 1; i <= 23; ++i) reject(i);
    map.slot[changed] = 0;
    reject(0);
    map.slot[changed] = 64;
    for (int invalid : {65, 255, 64, 2}) {
        map.slot[0] = invalid;
        reject(0);
    }
    std::printf("PASS 63 rows, %u rejections, 2 launch failures, no GPU\n", rejected);
}
