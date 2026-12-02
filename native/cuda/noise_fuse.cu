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

__global__ void fuse_rows_kernel(NoiseWords words, int rows, int inner, int rank,
                                 const std::int8_t* signal, const std::uint32_t* pairs,
                                 std::int8_t* noisy) {
    const int row = static_cast<int>(blockIdx.x);
    if (row >= rows) return;
    __shared__ std::int8_t uniform[neuro::noise::kRank];
    // Rank 128 is four independent keyed blocks. One thread each, instead of
    // four serial hashes on thread 0.
    if (rank == neuro::noise::kRank && threadIdx.x < 4) {
        const int block = row * 4 + static_cast<int>(threadIdx.x);
        std::uint8_t message[64];
        std::uint8_t digest[32];
        neuro::noise::noise_message(block, 0, words.label, message);
        neuro::noise::keyed_digest_64(words.key, message, digest);
        std::int8_t* out = uniform + static_cast<int>(threadIdx.x) * 32;
        for (int byte = 0; byte < 32; ++byte)
            out[byte] = static_cast<std::int8_t>((digest[byte] & 63) - 16);
    } else if (threadIdx.x == 0) {
        neuro::noise::uniform_row(row, rank, words.label, words.key, uniform);
    }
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
                                std::uint32_t* pairs, std::int8_t* noisy, cudaStream_t stream) {
    if (!signal || !key || !label || !pairs || !noisy || rows < 1 || inner != neuro::noise::kInner ||
        rank != neuro::noise::kRank)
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
    fuse_rows_kernel<<<rows, 128, 0, stream>>>(words, rows, inner, rank, signal, pairs, noisy);
    return cudaGetLastError();
}
