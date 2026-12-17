#pragma once

// One-block keyed BLAKE3 and the pinned Pearl A-noise row.
// This matches portable blake3_hasher_init_keyed + update(64) + finalize(32),
// then pearl_fuse_noise_row_a_buf. It is not a second hash definition: the
// host test compares it to those pinned functions before a GPU launch.

#include <stddef.h>
#include <stdint.h>

#if defined(__CUDACC__)
#define NEURO_HD __host__ __device__
#else
#define NEURO_HD
#endif

namespace neuro::noise {

inline constexpr int kBlakeBlock = 64;
inline constexpr int kRank = 128;
inline constexpr int kInner = 4096;
inline constexpr uint8_t kKeyedRootFlags = 27; // CHUNK_START|CHUNK_END|ROOT|KEYED_HASH

#define NEURO_BLAKE_IV \
    0x6A09E667u, 0xBB67AE85u, 0x3C6EF372u, 0xA54FF53Au, \
    0x510E527Fu, 0x9B05688Cu, 0x1F83D9ABu, 0x5BE0CD19u
#define NEURO_BLAKE_SCHEDULE \
    {0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15}, \
    {2, 6, 3, 10, 7, 0, 4, 13, 1, 11, 12, 5, 9, 14, 15, 8}, \
    {3, 4, 10, 12, 13, 2, 7, 14, 6, 5, 9, 0, 11, 15, 8, 1}, \
    {10, 7, 12, 9, 14, 3, 13, 15, 4, 0, 11, 2, 5, 8, 1, 6}, \
    {12, 13, 9, 11, 15, 10, 14, 8, 7, 2, 5, 3, 0, 1, 6, 4}, \
    {9, 14, 11, 5, 8, 12, 15, 1, 13, 3, 0, 10, 2, 6, 4, 7}, \
    {11, 15, 5, 0, 1, 9, 8, 6, 14, 10, 2, 12, 3, 4, 7, 13}

static constexpr uint32_t kIv[8] = {NEURO_BLAKE_IV};
static constexpr uint8_t kSchedule[7][16] = {NEURO_BLAKE_SCHEDULE};

#if defined(__CUDACC__)
// Host constexpr is invisible to device code. Constant memory is the device copy.
static __device__ __constant__ uint32_t kIvDevice[8] = {NEURO_BLAKE_IV};
static __device__ __constant__ uint8_t kScheduleDevice[7][16] = {NEURO_BLAKE_SCHEDULE};
#endif

NEURO_HD inline uint32_t iv_word(int index) {
#if defined(__CUDA_ARCH__)
    return kIvDevice[index];
#else
    return kIv[index];
#endif
}

NEURO_HD inline uint8_t schedule_word(int round, int lane) {
#if defined(__CUDA_ARCH__)
    return kScheduleDevice[round][lane];
#else
    return kSchedule[round][lane];
#endif
}

NEURO_HD inline uint32_t rotr32(uint32_t word, unsigned count) {
    return (word >> count) | (word << (32u - count));
}

NEURO_HD inline uint32_t load32(const uint8_t* bytes) {
    return (uint32_t)bytes[0] | ((uint32_t)bytes[1] << 8) | ((uint32_t)bytes[2] << 16) |
           ((uint32_t)bytes[3] << 24);
}

NEURO_HD inline void store32(uint8_t* bytes, uint32_t word) {
    bytes[0] = (uint8_t)word;
    bytes[1] = (uint8_t)(word >> 8);
    bytes[2] = (uint8_t)(word >> 16);
    bytes[3] = (uint8_t)(word >> 24);
}

NEURO_HD inline uint32_t mul_hi_u32(uint32_t left, uint32_t right) {
    return (uint32_t)(((uint64_t)left * right) >> 32);
}

NEURO_HD inline void mix(uint32_t state[16], int a, int b, int c, int d, uint32_t x, uint32_t y) {
    state[a] = state[a] + state[b] + x;
    state[d] = rotr32(state[d] ^ state[a], 16);
    state[c] = state[c] + state[d];
    state[b] = rotr32(state[b] ^ state[c], 12);
    state[a] = state[a] + state[b] + y;
    state[d] = rotr32(state[d] ^ state[a], 8);
    state[c] = state[c] + state[d];
    state[b] = rotr32(state[b] ^ state[c], 7);
}

NEURO_HD inline void digest_round(uint32_t state[16], const uint32_t words[16], const uint8_t schedule[16]) {
    mix(state, 0, 4, 8, 12, words[schedule[0]], words[schedule[1]]);
    mix(state, 1, 5, 9, 13, words[schedule[2]], words[schedule[3]]);
    mix(state, 2, 6, 10, 14, words[schedule[4]], words[schedule[5]]);
    mix(state, 3, 7, 11, 15, words[schedule[6]], words[schedule[7]]);
    mix(state, 0, 5, 10, 15, words[schedule[8]], words[schedule[9]]);
    mix(state, 1, 6, 11, 12, words[schedule[10]], words[schedule[11]]);
    mix(state, 2, 7, 8, 13, words[schedule[12]], words[schedule[13]]);
    mix(state, 3, 4, 9, 14, words[schedule[14]], words[schedule[15]]);
}

// First 32 bytes of compress_xof. For this single full block that is the
// keyed root digest.
template<bool FixedSchedule = false>
NEURO_HD inline void keyed_digest_64(const uint8_t key[32], const uint8_t block[64], uint8_t out[32]) {
    uint32_t words[16];
    for (int i = 0; i < 16; ++i) words[i] = load32(block + 4 * i);
    uint32_t state[16];
    for (int i = 0; i < 8; ++i) state[i] = load32(key + 4 * i);
    for (int i = 0; i < 4; ++i) state[8 + i] = iv_word(i);
    state[12] = 0;
    state[13] = 0;
    state[14] = 64;
    state[15] = kKeyedRootFlags;
    if constexpr (FixedSchedule) {
        // Constant indices let the packed scan keep all 16 words in registers.
        // Generate them from the same permutation as the portable path.
        constexpr uint8_t order[7][16] = {NEURO_BLAKE_SCHEDULE};
#if defined(__CUDA_ARCH__)
#pragma unroll
#endif
        for (int round = 0; round < 7; ++round)
            digest_round(state, words, order[round]);
    } else {
        for (int round = 0; round < 7; ++round) {
            uint8_t schedule[16];
            for (int lane = 0; lane < 16; ++lane) schedule[lane] = schedule_word(round, lane);
            digest_round(state, words, schedule);
        }
    }
    for (int i = 0; i < 8; ++i) store32(out + 4 * i, state[i] ^ state[8 + i]);
}

// msg[64] = zeros, int32le(1+index) at prepend*4, label at byte 32.
// The pinned donor puts the constant A/B label in the message and uses the
// noise seed as the keyed-BLAKE3 key.
NEURO_HD inline void noise_message(int index, int prepend, const uint8_t label[32], uint8_t msg[64]) {
    for (int i = 0; i < 64; ++i) msg[i] = 0;
    const uint32_t prepared = (uint32_t)(1 + index);
    store32(msg + prepend * 4, prepared);
    for (int i = 0; i < 32; ++i) msg[32 + i] = label[i];
}

NEURO_HD inline void uniform_row(int row, int rank, const uint8_t label[32], const uint8_t key[32],
                                 int8_t* row_out) {
    const int start = row * rank;
    int block = start / 32;
    int written = 0;
    while (block * 32 < start + rank) {
        uint8_t msg[64];
        uint8_t digest[32];
        noise_message(block, 0, label, msg);
        keyed_digest_64(key, msg, digest);
        for (int byte = 0; byte < 32; ++byte) {
            const int idx = block * 32 + byte;
            if (idx >= start && idx < start + rank)
                row_out[written++] = (int8_t)((digest[byte] & 63) - 16);
        }
        ++block;
    }
}

namespace detail {
template<class Index>
NEURO_HD inline void perm_group_into(int column0, const uint8_t label[32], const uint8_t key[32],
                                     int inner, int rank, Index* pairs) {
    const uint32_t mask = (uint32_t)(rank - 1);
    uint8_t msg[64];
    uint8_t digest[32];
    noise_message(column0 / 8, 1, label, msg);
    keyed_digest_64(key, msg, digest);
    for (int lane = 0; lane < 8; ++lane) {
        const int column = column0 + lane;
        if (column >= inner) break;
        const uint32_t word = load32(digest + lane * 4);
        const uint32_t first = word & mask;
        const uint32_t second = first ^ (1u + mul_hi_u32((uint32_t)(rank - 1), word));
        pairs[column * 2] = static_cast<Index>(first);
        pairs[column * 2 + 1] = static_cast<Index>(second);
    }
}
} // namespace detail

NEURO_HD inline void perm_group(int column0, const uint8_t label[32], const uint8_t key[32], int inner, int rank,
                                uint32_t* pairs) {
    detail::perm_group_into(column0, label, key, inner, rank, pairs);
}

// At rank 128 both the masked first index and its XOR partner fit in seven bits.
// Keep arbitrary-rank callers on the original 32-bit representation.
NEURO_HD inline void compact_perm_group(int column0, const uint8_t label[32], const uint8_t key[32],
                                        uint8_t* pairs) {
    static_assert(kRank == 128 && kInner == 4096);
    detail::perm_group_into(column0, label, key, kInner, kRank, pairs);
}

NEURO_HD inline void perm_pairs(const uint8_t label[32], const uint8_t key[32], int inner, int rank,
                                uint32_t* pairs) {
    for (int col = 0; col < inner; col += 8)
        perm_group(col, label, key, inner, rank, pairs);
}

NEURO_HD inline void fuse_row_a(int row, int inner, int rank, const uint8_t label[32],
                                const uint8_t key[32], const uint32_t* pairs,
                                const int8_t* signal_row, int8_t* noisy_row, int8_t* uniform) {
    uniform_row(row, rank, label, key, uniform);
    for (int col = 0; col < inner; ++col) {
        const int32_t positive = (int32_t)uniform[pairs[col * 2]];
        const int32_t negative = (int32_t)uniform[pairs[col * 2 + 1]];
        const int8_t noise = (int8_t)(positive - negative);
        noisy_row[col] = (int8_t)((int32_t)signal_row[col] + (int32_t)noise);
    }
}

}  // namespace neuro::noise
