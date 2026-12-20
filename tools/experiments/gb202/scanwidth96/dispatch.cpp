// SPDX-License-Identifier: MIT
// Link to one nvcc 13 host object on Linux. No CUDA runtime or driver.
#include "jackpot.cuh"
#include <cassert>
#include <cstdio>
#include <cstring>
#include <initializer_list>
#ifdef NDEBUG
#error Enable assertions for the dispatch test
#endif

namespace {
void* fat;
const void* entry;
dim3 grid, block;
cudaStream_t stream;
cudaError_t status;
unsigned launches, reads;
int tiles;
bool narrow, pending;
std::uint32_t transcript[2];
unsigned winner;
std::uint8_t seed[32], bound[32];
}

extern "C" {
void** __cudaRegisterFatBinary(void*) { return &fat; }
void __cudaRegisterFatBinaryEnd(void**) {}
void __cudaUnregisterFatBinary(void**) {}
void __cudaRegisterVar(void**, char*, char*, const char*, int, size_t, int, int) {}
void __cudaRegisterFunction(void**, const char* p, char*, const char* name, int, uint3*, uint3*,
                            dim3*, dim3*, int*) {
    assert(!entry && p && std::strstr(name, "jackpot_scan_kernel"));
    entry = p;
}
unsigned __cudaPushCallConfiguration(dim3 g, dim3 b, size_t n, cudaStream_t s) {
    assert(!pending && n == 0 && s == stream);
    pending = true;
    grid = g;
    block = b;
    return 0;
}
cudaError_t __cudaPopCallConfiguration(dim3* g, dim3* b, size_t* n, void* s) {
    assert(pending);
    pending = false;
    *g = grid;
    *b = block;
    *n = 0;
    *static_cast<cudaStream_t*>(s) = stream;
    return cudaSuccess;
}
cudaError_t __cudaGetKernel(cudaKernel_t* handle, const void* fn) {
    assert(entry && fn == entry);
    *handle = reinterpret_cast<cudaKernel_t>(const_cast<void*>(fn));
    return cudaSuccess;
}
cudaError_t __cudaLaunchKernel(cudaKernel_t fn, dim3 g, dim3 b, void** a, size_t n, cudaStream_t s) {
    assert(!pending && fn && fn == entry && n == 0 && s == stream && launches == reads);
    assert(g.y == 1 && g.z == 1 && b.y == 1 && b.z == 1 && tiles > 0);
    JackpotScan scan{};
    std::memcpy(&scan, a[0], sizeof scan);
    assert(scan.tiles == tiles && scan.transcript == transcript && scan.winner == &winner);
    assert(!std::memcmp(scan.seed, seed, 32) && !std::memcmp(scan.bound, bound, 32));
    const unsigned count = static_cast<unsigned>(tiles);
    const unsigned width = narrow && count == 61440 ? 128 : 256;
    assert(b.x == width && g.x == 1 + (count - 1) / width);
    // Enumerate the unchanged linear index and the predicate on the captured grid.
    unsigned next = 0;
    for (unsigned x = 0; x < g.x; ++x) {
        for (unsigned t = 0; t < b.x; ++t) {
            unsigned i = x * b.x + t;
            if (i < count) {
                assert(next == i);
                ++next;
            }
        }
    }
    assert(next == count);
    ++launches;
    return cudaSuccess;
}
cudaError_t cudaGetLastError() {
    assert(launches == reads + 1);
    ++reads;
    return status;
}
}

int main(int argc, char** argv) {
    assert(argc == 2 && (!std::strcmp(argv[1], "0") || !std::strcmp(argv[1], "1")));
    narrow = argv[1][0] == '1';
    for (int i = 0; i < 32; ++i) {
        seed[i] = static_cast<std::uint8_t>(i + 1);
        bound[i] = static_cast<std::uint8_t>(255 - i);
    }
    for (bool custom : {false, true}) {
        stream = custom ? reinterpret_cast<cudaStream_t>(&winner) : nullptr;
        for (int t : {1, 127, 128, 129, 255, 256, 257, 61439, 61440, 61441, 72192, 524288}) {
            tiles = t;
            const auto prior = launches;
            status = custom ? cudaErrorInvalidConfiguration : cudaSuccess;
            assert(launch_jackpot_scan(transcript, tiles, seed, bound, &winner, stream) == status);
            assert(launches == prior + 1 && reads == launches && !pending);
            if (!custom && t >= 61439 && t <= 61441)
                std::printf("%d %u x %u\n", t, grid.x, block.x);
        }
    }
    const auto prior = launches;
    for (int i = 0; i < 6; ++i) {
        tiles = i == 0 ? 0 : (i == 1 ? -1 : 61440);
        const auto rc = launch_jackpot_scan(i == 2 ? nullptr : transcript, tiles,
            i == 3 ? nullptr : seed, i == 4 ? nullptr : bound, i == 5 ? nullptr : &winner, stream);
        assert(rc == cudaErrorInvalidValue && launches == prior && reads == prior && !pending);
    }
    std::printf("PASS %u intercepted launches, 6 rejected calls, CPU only\n", launches);
}
