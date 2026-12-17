// SPDX-License-Identifier: MIT
#pragma once

#include <cuda_runtime_api.h>
#include <cstdint>
#include "neuro/jackpot.hpp"

// By-value snapshot. A batch producer can replace its input immediately
// after enqueue, while the stream still owns the transcript and winner.
struct JackpotScan {
    const std::uint32_t* transcript;
    unsigned* winner;
    int tiles;
    std::uint8_t seed[32];
    std::uint8_t bound[32];
};

#ifdef __CUDACC__
template<bool FixedSchedule>
__device__ __forceinline__ void jackpot_tile_digest(const JackpotScan& scan, int tile, std::uint8_t hash[32]) {
    std::uint8_t message[64];
    if constexpr (FixedSchedule) {
        // At K4096 the reference rotate-XOR visits each word exactly twice.
        constexpr int words = neuro::jackpot::kMessageWords;
        static_assert(neuro::fullk::milestones == 2 * words);
#pragma unroll
        for (int q = 0; q < words; ++q) {
            const auto first = scan.transcript[q * scan.tiles + tile];
            const auto second = scan.transcript[(q + words) * scan.tiles + tile];
            neuro::noise::store32(message + 4 * q, ((first << 13) | (first >> 19)) ^ second);
        }
    } else {
        neuro::jackpot::tile_message(scan.transcript, scan.tiles, tile, neuro::fullk::milestones, message);
    }
    neuro::noise::keyed_digest_64<FixedSchedule>(scan.seed, message, hash);
}

template<bool FixedSchedule = false>
__device__ __forceinline__ void scan_jackpot_tile(const JackpotScan& scan, int tile) {
    std::uint8_t hash[32];
    jackpot_tile_digest<FixedSchedule>(scan, tile, hash);
    if (neuro::jackpot::hash_at_most(hash, scan.bound)) atomicMin(scan.winner, static_cast<unsigned>(tile));
}
#endif

// One thread per tile. `winner` is a device unsigned, already set to 0xFFFFFFFF.
// The smallest meeting tile index is stored with atomicMin. No allocation and
// no synchronization. The hash itself is not returned.
cudaError_t launch_jackpot_scan(const std::uint32_t* transcript, int tiles,
                                const std::uint8_t seed[32], const std::uint8_t bound[32],
                                unsigned* winner, cudaStream_t stream);
