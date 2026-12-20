// SPDX-License-Identifier: MIT
// Execute the two extracted CUDA bodies sequentially. This cannot test warp scheduling.
#include "../rowcheck92/roworacle93.hpp"
#include <algorithm>
#include <cassert>
#include <iostream>
#include <type_traits>

#define __host__
#define __device__
#define __global__
#define __grid_constant__
#define __forceinline__ inline
#define __launch_bounds__(n)
#define __shared__ static
#define __syncthreads() do { if (fill_lut) return; } while (false)
#include "layout.inc"

namespace neuro::noise {
constexpr int kInner = 4096, kRank = 128;
}
struct CompactRows { std::uint8_t slot[1536]; };
struct alignas(8) uint2 { unsigned x, y; };
struct alignas(16) uint4 { unsigned x, y, z, w; };
static_assert(sizeof(unsigned) == 4 && __BYTE_ORDER__ == __ORDER_LITTLE_ENDIAN__);
static uint4 make_uint4(unsigned x, unsigned y, unsigned z, unsigned w) { return {x, y, z, w}; }
static unsigned __byte_perm(unsigned a, unsigned b, unsigned pattern) {
    unsigned out = 0;
    const auto both = a | (std::uint64_t(b) << 32);
    for (unsigned i = 0; i < 4; ++i) {
        const unsigned select = (pattern >> (4 * i)) & 15;
        assert(select < 8);
        out |= unsigned((both >> (8 * select)) & 255) << (8 * i);
    }
    return out;
}

static struct { int x, y; } blockIdx, threadIdx;
static bool fill_lut;
static constexpr int fused_packed_stripes = WIDTH;
namespace before {
static unsigned adds;
#include "stock.inc"
}
namespace after {
static unsigned adds;
#include "apply.inc"
}

namespace ro = roworacle93_detail;
using Bytes = std::vector<std::int8_t>;
using Map = std::array<std::uint8_t, ro::kRows>;

static void check(const Map& slots, int empty) {
    CompactRows layout{};
    std::copy(slots.begin(), slots.end(), layout.slot);
    Bytes signal(ro::kSignalBytes), pairs(ro::kPairsBytes), uniform(ro::kUniformBytes);
    for (unsigned i = 0; i < signal.size(); ++i)
        signal[i] = static_cast<std::int8_t>(int((i * 13 + i / 4096 * 71) % 256) - 128);
    for (unsigned i = 0; i < uniform.size(); ++i)
        uniform[i] = static_cast<std::int8_t>(int((i * 17 + i / 128 * 31) % 64) - 16);
    for (unsigned c = 0; c < ro::kInner; ++c) {
        pairs[2 * c] = (c * 19) % 128;
        pairs[2 * c + 1] = (c * 19 + 15 + (c % 3) * 2) % 128;
    }
    // Both signs of the largest possible difference, including the last row.
    for (unsigned r = 0; r < ro::kRows; ++r) {
        uniform[r * 128] = r % 2 ? 47 : -16;
        uniform[r * 128 + 127] = r % 2 ? -16 : 47;
    }
    pairs[0] = pairs.back() = 0;
    pairs[1] = pairs[ro::kPairsBytes - 2] = 127;
    assert(reinterpret_cast<std::uintptr_t>(pairs.data()) % alignof(uint2) == 0);

    auto run = [&](auto kernel, int poison) {
        Bytes out(ro::kNoisyBytes, poison);
        auto invoke = [&]() {
            kernel(int(ro::kRows), int(ro::kInner), signal.data(),
                   reinterpret_cast<const std::uint32_t*>(pairs.data()), uniform.data(),
                   out.data(), layout);
        };
        for (blockIdx.y = 0; blockIdx.y < int(ro::kRows / 4); ++blockIdx.y) {
            for (blockIdx.x = 0; blockIdx.x < WIDTH; ++blockIdx.x) {
                // All 128 LUT producers reach the barrier before any consumer.
                // Repeated stores in the second pass write identical bytes.
                fill_lut = true;
                for (threadIdx.x = 0; threadIdx.x < 128; ++threadIdx.x) invoke();
                fill_lut = false;
                for (threadIdx.x = 0; threadIdx.x < 256; ++threadIdx.x) invoke();
            }
        }
        check_packed93(signal, uniform, pairs, out, slots, 63);
        return out;
    };
    before::adds = after::adds = 0;
    const Bytes old = run(before::fuse_apply_quad_kernel<WIDTH, CompactRows, true>, 90);
    const Bytes now = run(after::fuse_apply_quad_kernel<WIDTH, CompactRows, true>, -91);
    assert(old == now && before::adds == ro::kNoisyBytes / 4);
    assert(after::adds == before::adds - empty * ro::kInner);
    std::cout << "S" << WIDTH << " empty=" << empty << " bytes=" << now.size()
              << " adds=" << before::adds << " -> " << after::adds << '\n';
}

int main() {
    Map spread{}, mixed{}, full{};
    for (int i = 0; i < 64; ++i) {
        spread[4 * (6 * i + 5) + i % 4] = i + 1;
        full[i] = i + 1;
    }
    int slot = 0;
    for (int mask = 0; mask < 16; ++mask)
        for (int lane = 0; lane < 4; ++lane)
            if (mask & (1 << lane)) mixed[4 * mask + lane] = ++slot;
    assert(slot == 32);
    // Eight more full groups up to row 1535.
    for (int row = ro::kRows - 32; row < int(ro::kRows); ++row) mixed[row] = ++slot;
    check(spread, 320);
    check(mixed, 361);
    check(full, 368);  // Last quad empty, first quad occupied.
    Map remap{};
    remap[7] = 64;  // 63 previous writes to the same row are obsolete.
    check(remap, 383);
}
