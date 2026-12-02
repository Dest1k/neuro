// SPDX-License-Identifier: MIT
#pragma once

// Tile jackpot for the contiguous 8x16, K=4096 profile.
// The message is the same rotate-xor as proof::evaluate_tile. The digest is
// one keyed BLAKE3 block. The bound is the already scaled big-endian target.

#include "neuro/fullk.hpp"
#include "neuro/noise_row.hpp"

#include <cstdint>

namespace neuro::jackpot {

inline constexpr int kMessageWords = 16;

NEURO_HD inline void tile_message(const std::uint32_t* transcript, int tiles, int tile, int milestones,
                                  std::uint8_t out[64]) {
    std::uint32_t message[kMessageWords] = {};
    for (int milestone = 0; milestone < milestones; ++milestone) {
        std::uint32_t word = message[milestone % kMessageWords];
        word = (word << 13) | (word >> 19);
        word ^= transcript[milestone * tiles + tile];
        message[milestone % kMessageWords] = word;
    }
    for (int word = 0; word < kMessageWords; ++word) noise::store32(out + 4 * word, message[word]);
}

// hash is a little-endian U256. bound is big-endian. Equal hashes meet the bound.
NEURO_HD inline bool hash_at_most(const std::uint8_t hash[32], const std::uint8_t bound[32]) {
    for (int byte = 0; byte < 32; ++byte) {
        const std::uint8_t high = hash[31 - byte];
        if (high != bound[byte]) return high < bound[byte];
    }
    return true;
}

// First row-major tile whose keyed digest meets bound, or -1. Host only.
inline int first_tile_at_most(const std::uint32_t* transcript, int rows, int cols, const std::uint8_t seed[32],
                              const std::uint8_t bound[32]) {
    const int tile_count = static_cast<int>(fullk::tile_count(fullk::Shape{rows, cols}));
    for (int tile = 0; tile < tile_count; ++tile) {
        std::uint8_t message[64];
        std::uint8_t hash[32];
        tile_message(transcript, tile_count, tile, fullk::milestones, message);
        noise::keyed_digest_64(seed, message, hash);
        if (hash_at_most(hash, bound)) return tile;
    }
    return -1;
}

}  // namespace neuro::jackpot
