// SPDX-License-Identifier: MIT
#include "jackpot.cuh"

#include "neuro/jackpot.hpp"

namespace {

struct JackpotWords {
    std::uint8_t seed[32];
    std::uint8_t bound[32];
};

__global__ void jackpot_scan_kernel(const std::uint32_t* transcript, int tiles, JackpotWords words,
                                    unsigned* winner) {
    const int tile = static_cast<int>(blockIdx.x * blockDim.x + threadIdx.x);
    if (tile >= tiles) return;
    std::uint8_t message[64];
    std::uint8_t hash[32];
    neuro::jackpot::tile_message(transcript, tiles, tile, neuro::fullk::milestones, message);
    neuro::noise::keyed_digest_64(words.seed, message, hash);
    if (neuro::jackpot::hash_at_most(hash, words.bound)) atomicMin(winner, static_cast<unsigned>(tile));
}

}  // namespace

cudaError_t launch_jackpot_scan(const std::uint32_t* transcript, int tiles, const std::uint8_t seed[32],
                                const std::uint8_t bound[32], unsigned* winner, cudaStream_t stream) {
    if (!transcript || tiles < 1 || !seed || !bound || !winner) return cudaErrorInvalidValue;
    JackpotWords words{};
    for (int byte = 0; byte < 32; ++byte) {
        words.seed[byte] = seed[byte];
        words.bound[byte] = bound[byte];
    }
    constexpr int threads = 256;
    const int blocks = (tiles + threads - 1) / threads;
    jackpot_scan_kernel<<<blocks, threads, 0, stream>>>(transcript, tiles, words, winner);
    return cudaGetLastError();
}
