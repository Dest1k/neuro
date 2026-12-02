// SPDX-License-Identifier: MIT
#include "noise_fuse.cuh"
#include "neuro/noise_row.hpp"

#include <cuda_runtime.h>

namespace {

struct NoiseWords {
    std::uint8_t key[32];
    std::uint8_t label[32];
};

__global__ void fuse_pairs_kernel(NoiseWords words, int inner, int rank, std::uint32_t* pairs) {
    const int group = static_cast<int>(blockIdx.x * blockDim.x + threadIdx.x);
    const int column0 = group * 8;
    if (column0 >= inner) return;
    neuro::noise::perm_group(column0, words.label, words.key, inner, rank, pairs);
}

// One thread per keyed block. Rank 128 is four blocks per row, 4096 hashes at
// 1024 rows, which is 128 warps. A 64-thread block spreads those warps across
// the SMs; a 256-thread block would leave most of them idle. The bytes match
// uniform_row: (digest[byte] & 63) - 16, packed little-endian.
__global__ void fuse_uniform_kernel(NoiseWords words, int rows, std::int8_t* uniform) {
    const int index = static_cast<int>(blockIdx.x * blockDim.x + threadIdx.x);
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

}  // namespace

cudaError_t launch_fuse_noisy_a(const std::int8_t* signal, const std::uint8_t key[32],
                                const std::uint8_t label[32], int rows, int inner, int rank,
                                std::uint32_t* pairs, std::int8_t* uniform, std::int8_t* noisy,
                                cudaStream_t stream) {
    if (!signal || !key || !label || !pairs || !uniform || !noisy || rows < 1 ||
        inner != neuro::noise::kInner || rank != neuro::noise::kRank)
        return cudaErrorInvalidValue;
    NoiseWords words{};
    for (int i = 0; i < 32; ++i) {
        words.key[i] = key[i];
        words.label[i] = label[i];
    }
    const int groups = inner / 8;
    fuse_pairs_kernel<<<(groups + 255) / 256, 256, 0, stream>>>(words, inner, rank, pairs);
    const cudaError_t pairs_error = cudaGetLastError();
    if (pairs_error != cudaSuccess) return pairs_error;
    const int hashes = rows * 4;
    fuse_uniform_kernel<<<(hashes + 63) / 64, 64, 0, stream>>>(words, rows, uniform);
    const cudaError_t uniform_error = cudaGetLastError();
    if (uniform_error != cudaSuccess) return uniform_error;
    fuse_apply_kernel<<<rows, 128, 0, stream>>>(rows, inner, signal, pairs, uniform, noisy);
    return cudaGetLastError();
}
