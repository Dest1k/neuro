// SPDX-License-Identifier: MIT
// CPU-only control-flow test. Link with rowcheck92.cpp, without CUDA libraries.
// Calls are synchronous. The pending flag checks drain-before-free on errors.
#include "noise_fuse.cuh"
#include "compact_layout.cuh"
#include "roworacle93.hpp"
#include <cassert>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <stdexcept>
#include <string>
#include <unordered_set>
#include <utility>
#ifdef NDEBUG
#error Enable assertions for the host test
#endif

void check_rowarg92(cudaStream_t);

namespace {
constexpr int inner = 4096, rows = 1536, rank = 128;
enum Fault { ok, null_stream, alloc, fill, upload, first_launch, second_launch,
             download, sync, release, missing_byte, skip_noisy, skip_uniform,
             skip_pairs, no_apply, no_uniform, no_pairs, wrong_signal, wrong_noisy, wrong_uniform, wrong_pairs,
             common_noisy, common_slot };
struct State {
    Fault fault = ok;
    bool injected = false, pending = false;
    int refs = 0, tests = 0, frees = 0, waits = 0, copies = 0;
    std::unordered_set<void*> live;
    CompactRows expected{};
} s;
cudaStream_t stream = reinterpret_cast<cudaStream_t>(&s);
bool inject(Fault f) {
    if (s.fault != f) return false;
    s.injected = true;
    return true;
}
void enqueue(cudaStream_t st) {
    assert(st == stream);
    s.pending = true;
}
// Forward placement uses the production layout. The checker has its own inverse.
void check_layout() {
    for (int row = 0; row < rows; ++row) {
        const int physical_row = neuro::compact::a_row(row);
        for (int col = 0; col < inner; ++col) {
            const int pos = neuro::compact::offset(physical_row, col);
            assert(pos >= 0 && pos < rows * inner);
            const auto back = roworacle93_detail::decode_physical(pos);
            assert(back.logical_row == static_cast<unsigned>(row));
            assert(back.logical_column == static_cast<unsigned>(col));
            assert(back.physical_row == static_cast<unsigned>(physical_row));
        }
    }
    std::printf("forward/inverse addresses %d\n", rows * inner);
}
void outputs(const std::int8_t* signal, const CompactRows& map,
             std::uint32_t* pairs, std::int8_t* uniform, std::int8_t* noisy) {
    auto* p = reinterpret_cast<std::uint8_t*>(pairs);
    // A skipped write must not leave the simulated apply with an invalid index.
    for (int i = 0; i < 2 * inner; ++i) assert(p[i] < rank);
    if (!inject(no_pairs)) {
        for (int k = 0; k < inner; ++k) {
            p[2 * k] = (k * 19 + k / 32) % rank;
            p[2 * k + 1] = (p[2 * k] + 37) % rank;
        }
    }
    if (!inject(no_uniform)) {
        for (int i = 0; i < rows * rank; ++i)
            uniform[i] = static_cast<std::int8_t>((i * 13 + i / rank * 7 + s.refs) % 64 - 16);
    }
    if (inject(no_apply)) return;
    auto* out = reinterpret_cast<std::uint8_t*>(noisy);
    for (int r = 0; r < rows; ++r) {
        int slot = map.slot[r];
        // Two deliberately identical bad results, including the first overwrite.
        if (r == 7 && s.refs == 16 && inject(common_slot)) slot = 8;
        const int physical = neuro::compact::a_row(r);
        const auto* u = uniform + r * rank;
        for (int k = 0; k < inner; ++k) {
            const int x = slot ? signal[(slot - 1) * inner + k] : 0;
            out[neuro::compact::offset(physical, k)] =
                static_cast<std::uint8_t>(x + u[p[2 * k]] - u[p[2 * k + 1]]);
        }
    }
    if (inject(common_noisy)) noisy[rows * inner - 1] ^= 1;
}
}

extern "C" {
cudaError_t cudaMalloc(void** ptr, std::size_t n) {
    if (s.live.size() == 5 && inject(alloc)) return cudaErrorMemoryAllocation;
    *ptr = std::malloc(n);
    assert(*ptr && s.live.insert(*ptr).second);
    return cudaSuccess;
}
cudaError_t cudaFree(void* ptr) {
    assert(!s.pending && s.live.erase(ptr) == 1);
    std::free(ptr);
    ++s.frees;
    // Simulate an error reported after release. Retrying would double-free.
    return s.frees == 1 && inject(release) ? cudaErrorUnknown : cudaSuccess;
}
const char* cudaGetErrorString(cudaError_t) { return "injected"; }
cudaError_t cudaStreamSynchronize(cudaStream_t st) {
    assert(st == stream);
    s.pending = false;
    return ++s.waits == 2 && inject(sync) ? cudaErrorUnknown : cudaSuccess;
}
cudaError_t cudaMemsetAsync(void* dst, int c, std::size_t n, cudaStream_t st) {
    enqueue(st);
    if (inject(fill)) return cudaErrorUnknown;
    std::memset(dst, c, n);
    return cudaSuccess;
}
cudaError_t cudaMemcpyAsync(void* dst, const void* src, std::size_t n,
                            cudaMemcpyKind kind, cudaStream_t st) {
    enqueue(st);
    if (kind == cudaMemcpyHostToDevice) {
        if (n == inner && inject(upload)) return cudaErrorUnknown;
    } else {
        assert(kind == cudaMemcpyDeviceToHost);
        if (inject(download)) return cudaErrorUnknown;
        ++s.copies;
        // Suppress BOTH copies after a good step, exposing stale equal buffers.
        if (s.tests == 2 && ((n == rows * inner && inject(skip_noisy)) ||
                             (n == rows * rank && inject(skip_uniform)) ||
                             (n == 2 * inner && inject(skip_pairs)))) return cudaSuccess;
    }
    std::memcpy(dst, src, n);
    return cudaSuccess;
}
}

cudaError_t launch_fuse_noisy_a(const std::int8_t* signal, const std::uint8_t*, const std::uint8_t*,
        int m, int k, int r, std::uint32_t* pairs, std::int8_t* uniform, std::int8_t* noisy,
        cudaStream_t st, const CompactRows* map, bool packed, const JackpotScan* previous) {
    enqueue(st);
    assert(m == rows && k == inner && r == rank && packed && map && !previous);
    assert(s.refs == s.tests);
    const int step = ++s.refs;
    const int logical = (step % 16 == 0 || step == 63) ? 7 : step == 62 ? 1535 : step;
    s.expected.slot[0] = 1;
    s.expected.slot[logical] = step + 1;
    assert(std::memcmp(map->slot, s.expected.slot, sizeof(map->slot)) == 0);
    if (inject(first_launch)) return cudaErrorUnknown;
    outputs(signal, *map, pairs, uniform, noisy);
    return cudaSuccess;
}

cudaError_t launch_fuse_noisy_a_rowarg(std::int8_t* signal, const std::uint8_t*, const std::uint8_t*,
        int m, int k, int r, std::uint32_t* pairs, std::int8_t* uniform, std::int8_t* noisy,
        cudaStream_t st, const CompactRows* map, const std::int8_t* row, std::size_t n, int a, int changed) {
    enqueue(st);
    ++s.tests;
    assert(a == s.refs && a == s.tests && a < 64 && n == inner);
    assert(m == rows && k == inner && r == rank && map && changed >= 0 && changed < m);
    assert(s.expected.slot[changed] == a + 1);
    assert(std::memcmp(map->slot, s.expected.slot, sizeof(map->slot)) == 0);
    if (inject(second_launch)) return cudaErrorUnknown;
    auto* slot = signal + a * inner;
    if (a == 1 && inject(missing_byte)) {
        const auto* at = static_cast<const std::int8_t*>(std::memchr(row, 0x96, n));
        assert(at);
        const auto i = static_cast<std::size_t>(at - row);
        std::memcpy(slot, row, i);
        std::memcpy(slot + i + 1, row + i + 1, n - i - 1);
    } else std::memcpy(slot, row, n);
    outputs(signal, *map, pairs, uniform, noisy);
    if (inject(wrong_signal)) signal[64 * inner - 1] ^= 1;
    if (inject(wrong_noisy)) noisy[rows * inner - 1] ^= 1;
    if (inject(wrong_uniform)) uniform[rows * rank - 1] ^= 1;
    if (inject(wrong_pairs)) reinterpret_cast<std::uint8_t*>(pairs)[2 * inner - 1] ^= 2;
    return cudaSuccess;
}

int main() {
    check_layout();
    int rejected = 0;
    for (const auto& test : {
        std::pair{"valid", ok}, {"null_stream", null_stream}, {"alloc", alloc}, {"fill", fill},
        {"upload", upload}, {"launch_ref", first_launch}, {"launch_new", second_launch},
        {"download", download}, {"sync", sync}, {"free", release}, {"missing_byte", missing_byte},
        {"skip_noisy", skip_noisy}, {"skip_uniform", skip_uniform}, {"skip_pairs", skip_pairs},
        {"no_apply", no_apply}, {"no_uniform", no_uniform}, {"no_pairs", no_pairs},
        {"wrong_signal", wrong_signal}, {"wrong_noisy", wrong_noisy},
        {"wrong_uniform", wrong_uniform}, {"wrong_pairs", wrong_pairs},
        {"common_noisy", common_noisy}, {"common_slot", common_slot}}) {
        s = State{};
        s.fault = test.second;
        bool accepted = false;
        try {
            check_rowarg92(s.fault == null_stream ? nullptr : stream);
            accepted = true;
        } catch (const std::invalid_argument&) {
            assert(s.fault == null_stream);
        } catch (const std::runtime_error& error) {
            assert(s.injected);
            if (s.fault == common_noisy || s.fault == common_slot) {
                const std::string message(error.what());
                assert(message.find("ROWORACLE93: noisy mismatch") == 0);
                if (s.fault == common_noisy) {
                    assert(s.tests == 1 && message.find("physical byte 6291455,") != std::string::npos);
                    assert(message.find("logical row 1535, column 4047,") != std::string::npos);
                } else {
                    assert(s.tests == 16 && message.find("logical row 7,") != std::string::npos);
                    assert(message.find("slot 17,") != std::string::npos);
                }
            }
        }
        assert(s.live.empty() && !s.pending);
        assert(s.frees == (s.fault == null_stream ? 0 : s.fault == alloc ? 5 : 8));
        if (s.fault == ok) assert(accepted && s.tests == 63 && s.copies == 504 && s.waits == 64);
        else {
            assert(s.injected || s.fault == null_stream);
            if (!accepted) ++rejected;
        }
        std::printf("%-15s %s steps=%d D2H=%d waits=%d frees=%d\n", test.first,
                    accepted ? "accepted" : "rejected", s.tests, s.copies, s.waits, s.frees);
    }
    std::printf("faults rejected %d/22\n", rejected);
    return rejected == 22 ? 0 : 1;
}
