// SPDX-License-Identifier: MIT
#include "noise_fuse.cuh"
#include "jackpot.cuh"
#include "compact_layout.cuh"
#include "neuro/noise_row.hpp"

#include <cuda_runtime.h>
#include <type_traits>

namespace {

constexpr int compact_rows = 1536;
constexpr int compact_tile_rows = compact_rows / neuro::fullk::hash_rows;
static_assert(neuro::fullk::compact_panel({compact_rows, 5120}));
#if defined(NEURO_FUSEWIDTH38)
constexpr int fused_packed_stripes = 2;
#else
constexpr int fused_packed_stripes = 4;
#endif

struct NoiseWords {
    std::uint8_t key[32];
    std::uint8_t label[32];
};

// One thread per keyed block. Rank 128 is four blocks per row, 4096 hashes at
// 1024 rows, which is 128 warps. A 64-thread block spreads those warps across
// the SMs; a 256-thread block would leave most of them idle. The bytes match
// uniform_row: (digest[byte] & 63) - 16, packed little-endian.
template<bool PackedOutput>
__device__ __forceinline__ void fuse_uniform_item(int index, const NoiseWords& words, int rows, int inner,
                                                  std::int8_t* uniform, std::uint32_t* pairs) {
    // Pair groups do not depend on the uniform blocks. Covering both in this
    // grid removes a launch. A short matrix can have fewer uniform blocks than
    // groups, so the grid is sized to the larger count.
    const int groups = inner / 8;
    if (index < groups) {
        if constexpr (PackedOutput)
            neuro::noise::compact_perm_group(index * 8, words.label, words.key,
                                              reinterpret_cast<std::uint8_t*>(pairs));
        else
            neuro::noise::perm_group(index * 8, words.label, words.key, inner, neuro::noise::kRank, pairs);
    }
    if (index >= rows * 4) return;
    std::uint8_t message[64];
    std::uint8_t digest[32];
    neuro::noise::noise_message(index, 0, words.label, message);
    neuro::noise::keyed_digest_64(words.key, message, digest);
    std::uint32_t packed[8];
#pragma unroll
    for (int word = 0; word < 8; ++word) {
        std::uint32_t value = 0;
#pragma unroll
        for (int byte = 0; byte < 4; ++byte) {
            const int sample = static_cast<int>(digest[word * 4 + byte] & 63) - 16;
            value |= static_cast<std::uint32_t>(static_cast<std::uint8_t>(sample)) << (byte * 8);
        }
        packed[word] = value;
    }
    auto* out = reinterpret_cast<std::uint32_t*>(uniform + static_cast<std::size_t>(index) * 32);
#pragma unroll
    for (int word = 0; word < 8; ++word) out[word] = packed[word];
}

template<bool PackedOutput>
__global__ void fuse_uniform_kernel(NoiseWords words, int rows, int inner, std::int8_t* uniform,
                                    std::uint32_t* pairs) {
    const int index = static_cast<int>(blockIdx.x * blockDim.x + threadIdx.x);
    fuse_uniform_item<PackedOutput>(index, words, rows, inner, uniform, pairs);
}

// The two ranges have disjoint outputs. The next GEMM cannot overwrite
// the previous transcript until the entire grid has finished on this stream.
__global__ void scan_and_uniform_kernel(JackpotScan previous, NoiseWords words,
                                         std::int8_t* uniform, std::uint32_t* pairs) {
    const int index = static_cast<int>(blockIdx.x * blockDim.x + threadIdx.x);
    if (index < previous.tiles)
        scan_jackpot_tile<true>(previous, index);
    else
        fuse_uniform_item<true>(index - previous.tiles, words, compact_rows, neuro::noise::kInner, uniform, pairs);
}

__global__ void fuse_apply_kernel(int rows, int inner, const std::int8_t* signal,
                                  const std::uint32_t* pairs, const std::int8_t* uniform_rows,
                                  std::int8_t* noisy) {
    const int row = static_cast<int>(blockIdx.x);
    if (row >= rows) return;
    __shared__ std::int8_t uniform[neuro::noise::kRank];
    const std::int8_t* row_uniform =
        uniform_rows + static_cast<std::size_t>(row) * static_cast<std::size_t>(neuro::noise::kRank);
    if (threadIdx.x < neuro::noise::kRank) uniform[threadIdx.x] = row_uniform[threadIdx.x];
    __syncthreads();
    const std::int8_t* signal_row = signal + static_cast<std::size_t>(row) * static_cast<std::size_t>(inner);
    std::int8_t* noisy_row = noisy + static_cast<std::size_t>(row) * static_cast<std::size_t>(inner);
    for (int col = static_cast<int>(threadIdx.x); col < inner; col += static_cast<int>(blockDim.x)) {
        const std::int32_t positive = static_cast<std::int32_t>(uniform[pairs[col * 2]]);
        const std::int32_t negative = static_cast<std::int32_t>(uniform[pairs[col * 2 + 1]]);
        const std::int8_t noise = static_cast<std::int8_t>(positive - negative);
        noisy_row[col] = static_cast<std::int8_t>(static_cast<std::int32_t>(signal_row[col]) +
                                                  static_cast<std::int32_t>(noise));
    }
}

// b contains four independently biased signed deltas, (pos - neg) + 128.
// Clear the high bit before addition to prevent carry into the next byte.
// Restore the two sign bits and undo the bias via a single XOR per byte.
__device__ __forceinline__ unsigned quad_noise_add(unsigned a, unsigned b) {
    constexpr unsigned hi = 0x80808080u;
    return ((a & ~hi) + (b & ~hi)) ^ ((a ^ b ^ hi) & hi);
}

struct DenseRows {};

template<int Stripes, class RowLayout = DenseRows, bool PackedOutput = false>
__global__ __launch_bounds__(256)
void fuse_apply_quad_kernel(int rows, int inner, const std::int8_t* signal,
                            const std::uint32_t* pairs, const std::int8_t* uniform_rows,
                            std::int8_t* noisy, const __grid_constant__ RowLayout layout) {
    static_assert(neuro::noise::kInner == 4096 && neuro::noise::kRank == 128);
    static_assert(Stripes == 2 || Stripes == 4);
    static_assert(!PackedOutput || (Stripes == fused_packed_stripes &&
                                     std::is_same_v<RowLayout, CompactRows>));
    constexpr int stride = neuro::noise::kInner / 4;
    constexpr int rank = neuro::noise::kRank;
    constexpr unsigned hi = 0x80808080u;
    const int row = static_cast<int>(blockIdx.y) * 4;
    if (row + 3 >= rows || inner != neuro::noise::kInner) return;
    const int tid = static_cast<int>(threadIdx.x);
    __shared__ unsigned lut[rank];
    if (tid < rank) {
        const auto* u = reinterpret_cast<const unsigned char*>(uniform_rows) + row * rank + tid;
        // The signed bytes -16..47 become 112..175. Differences stay exact.
        lut[tid] = (unsigned(u[0]) | (unsigned(u[rank]) << 8) |
                    (unsigned(u[2 * rank]) << 16) | (unsigned(u[3 * rank]) << 24)) ^ hi;
    }
    __syncthreads();

    const auto* src = reinterpret_cast<const unsigned*>(signal);
    const int begin = static_cast<int>(blockIdx.x) * (stride / Stripes) + tid;
    #pragma unroll
    for (int step = 0; step < 4 / Stripes; ++step) {
        const int col = begin + step * 256;
        uint4 a, b;
        if constexpr (PackedOutput) {
            // Four consecutive positive/negative pairs per thread, little endian.
            const uint2 indices = reinterpret_cast<const uint2*>(pairs)[col];
            a = make_uint4(indices.x & 255, (indices.x >> 8) & 255,
                           (indices.x >> 16) & 255, indices.x >> 24);
            b = make_uint4(indices.y & 255, (indices.y >> 8) & 255,
                           (indices.y >> 16) & 255, indices.y >> 24);
        } else {
            const auto* ij = reinterpret_cast<const uint4*>(pairs);
            a = ij[2 * col];
            b = ij[2 * col + 1];
        }
        // Each block computes the same four rows. Slot selection is
        // uniform across threads. No traffic for untouched signal rows.
        unsigned sg[4];
        #pragma unroll
        for (int i = 0; i < 4; ++i) {
            if constexpr (std::is_same_v<RowLayout, CompactRows>) {
                const int slot = layout.slot[row + i];
                sg[i] = slot ? src[(slot - 1) * stride + col] : 0;
            } else {
                sg[i] = src[(row + i) * stride + col];
            }
        }

        // 4 rows in each word. Each (pos - neg + 128) lies in 65..191,
        // so the final packed difference has no inter-byte borrows.
        const unsigned d0 = lut[a.x] - lut[a.y] + hi;
        const unsigned d1 = lut[a.z] - lut[a.w] + hi;
        const unsigned d2 = lut[b.x] - lut[b.y] + hi;
        const unsigned d3 = lut[b.z] - lut[b.w] + hi;

        // Transpose the four columns into four adjacent-byte row vectors.
        const unsigned a01 = __byte_perm(d0, d1, 0x5140);
        const unsigned b01 = __byte_perm(d2, d3, 0x5140);
        const unsigned a23 = __byte_perm(d0, d1, 0x7362);
        const unsigned b23 = __byte_perm(d2, d3, 0x7362);
        // A logical quad starts on a multiple of four. Its physical rows
        // differ by eight, sharing the same K64 panel and bank swizzle.
        // Each half warp writes one aligned 64-byte segment per row.
        constexpr int row_step = PackedOutput ? 8 * 64 / 4 : stride;
        unsigned* dst;
        if constexpr (PackedOutput) {
            const int p = neuro::compact::a_row(row);
            dst = reinterpret_cast<unsigned*>(noisy + neuro::compact::offset(p, col * 4));
        } else {
            dst = reinterpret_cast<unsigned*>(noisy) + row * stride + col;
        }
        dst[0]            = quad_noise_add(sg[0], __byte_perm(a01, b01, 0x5410));
        dst[row_step]     = quad_noise_add(sg[1], __byte_perm(a01, b01, 0x7632));
        dst[2 * row_step] = quad_noise_add(sg[2], __byte_perm(a23, b23, 0x5410));
        dst[3 * row_step] = quad_noise_add(sg[3], __byte_perm(a23, b23, 0x7632));
    }
}

}  // namespace

cudaError_t launch_fuse_noisy_a(const std::int8_t* signal, const std::uint8_t key[32],
                                const std::uint8_t label[32], int rows, int inner, int rank,
                                std::uint32_t* pairs, std::int8_t* uniform, std::int8_t* noisy,
                                cudaStream_t stream, const CompactRows* packed, bool packed_output,
                                const JackpotScan* previous) {
    if (!signal || !key || !label || !pairs || !uniform || !noisy || rows < 1 ||
        inner != neuro::noise::kInner || rank != neuro::noise::kRank)
        return cudaErrorInvalidValue;
    const bool vectorized = rows % 4 == 0 && rows / 4 <= 65535 &&
        reinterpret_cast<std::uintptr_t>(pairs) % 16 == 0 &&
        reinterpret_cast<std::uintptr_t>(signal) % 4 == 0 &&
        reinterpret_cast<std::uintptr_t>(noisy) % 4 == 0;
    if (packed_output && !packed) return cudaErrorInvalidValue;
    if (previous && (!packed_output || !previous->transcript || !previous->winner ||
                     previous->tiles <= 0 || previous->tiles % compact_tile_rows != 0 ||
                     !neuro::fullk::compact_panel({compact_rows,
                         previous->tiles / compact_tile_rows * neuro::fullk::hash_cols})))
        return cudaErrorInvalidValue;
    if (packed) {
        if (!vectorized || rows != compact_rows) return cudaErrorInvalidValue;
        for (const auto slot : packed->slot)
            if (slot > 64) return cudaErrorInvalidValue;
    }
    NoiseWords words{};
    for (int i = 0; i < 32; ++i) {
        words.key[i] = key[i];
        words.label[i] = label[i];
    }
    const int groups = inner / 8;
    const int hashes = rows * 4;
    const int work = hashes > groups ? hashes : groups;
    if (previous) {
        constexpr int threads = 128;
        const int blocks = (previous->tiles + work + threads - 1) / threads;
        scan_and_uniform_kernel<<<blocks, threads, 0, stream>>>(*previous, words, uniform, pairs);
    } else if (packed_output)
        fuse_uniform_kernel<true><<<(work + 63) / 64, 64, 0, stream>>>(words, rows, inner, uniform, pairs);
    else
        fuse_uniform_kernel<false><<<(work + 63) / 64, 64, 0, stream>>>(words, rows, inner, uniform, pairs);
    const cudaError_t uniform_error = cudaGetLastError();
    if (uniform_error != cudaSuccess) return uniform_error;
    if (packed_output) {
        fuse_apply_quad_kernel<fused_packed_stripes, CompactRows, true>
            <<<dim3(fused_packed_stripes, rows / 4), 256, 0, stream>>>(
                rows, inner, signal, pairs, uniform, noisy, *packed);
    } else if (packed) {
        fuse_apply_quad_kernel<4, CompactRows><<<dim3(4, rows / 4), 256, 0, stream>>>(
            rows, inner, signal, pairs, uniform, noisy, *packed);
    } else if (vectorized) {
        if (rows <= 1024) {
            fuse_apply_quad_kernel<2><<<dim3(2, rows / 4), 256, 0, stream>>>(
                rows, inner, signal, pairs, uniform, noisy, DenseRows{});
        } else {
            fuse_apply_quad_kernel<4><<<dim3(4, rows / 4), 256, 0, stream>>>(
                rows, inner, signal, pairs, uniform, noisy, DenseRows{});
        }
    } else {
        fuse_apply_kernel<<<rows, 128, 0, stream>>>(rows, inner, signal, pairs, uniform, noisy);
    }
    return cudaGetLastError();
}
