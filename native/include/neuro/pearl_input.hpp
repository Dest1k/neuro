#pragma once

#include "neuro/fullk.hpp"

#include <array>
#include <cstddef>
#include <cstdint>
#include <functional>
#include <memory>
#include <vector>

namespace neuro::pearl {

using Digest = std::array<std::uint8_t, 32>;
inline constexpr int header_bytes = 76;
inline constexpr int attempt_seed_bytes = 32;
inline constexpr std::uint32_t max_attempts = 64;

// A bounded reproducible zero-B attempt, not a live pool job or a complete miner.
// Header and seed are byte vectors so the boundary can reject malformed lengths.
struct Request {
    fullk::Shape shape{128, 128};
    std::vector<std::uint8_t> header;
    std::vector<std::uint8_t> seed;
    int cert_version = 3;
    int tile_rows = 8;
    int tile_cols = 16;
    std::uint32_t attempt_index = 0;
    // Leave noisy A unwritten. Commitments, signal, and both noise seeds are
    // still produced. A CUDA callback can fuse A, and a later hit can call
    // fuse_noisy_a. The default path still returns the fused matrix.
    bool defer_a_noise = false;
    // With defer_a_noise, avoid copying full matrices into the result.
    // signal_a is one row on a fresh attempt zero or a one-index advance,
    // the full signal on other replays and multi-row jumps, and empty when this
    // attempt is already cached. Noisy A, noisy Bt, and zero signal Bt stay
    // empty. Stamps and commitments are still set. fuse_noisy_a restores the
    // full matrices from the process cache before it fuses. Illegal alone.
    bool narrow_deferred = false;
};

struct PreparedInput {
    fullk::Input noisy;
    std::vector<std::int8_t> signal_a;
    std::vector<std::int8_t> signal_bt;
    Digest job_key{};
    Digest commitment_a{};
    Digest commitment_b{};
    Digest a_noise_seed{};
    Digest b_noise_seed{};
    int changed_row = -1;
    std::vector<int> mutation_rows;
    Digest row_seed{};
    // Process-local identity of signal_a. Zero is never issued. A CUDA resident
    // buffer reuses this stamp and applies only changed_row when the attempt
    // advances by one. Replay and suspend start a new upload.
    std::uint64_t signal_stamp = 0;
    // Attempt index currently stored for signal_stamp. Resume keeps the stamp
    // and advances this index. A proof hit refuses the cache if they disagree.
    std::uint32_t signal_attempt = 0;
};

// Attempt 0 preserves the supplied seed. Later row seeds are unkeyed BLAKE3 of
// ASCII "neuro/zero-b/row-seed/v1" (without NUL), root seed[32], and index u32LE.
// This deterministic test/search policy is not a production entropy source.
Digest derive_row_seed(const std::vector<std::uint8_t>& root_seed, std::uint32_t index);

// Requires a fullk::valid_panel shape, header[76], seed[32], certificate
// version 2 (legacy seed binding) or 3, and contiguous 8x16 transcript tiles.
// Invalid input throws std::invalid_argument before donor functions are called.
// Requires attempt_index in [0,63]. Starts A/Bt at zero, replays mutations 0..i
// retaining all earlier rows (and overwriting collisions), commits, derives noise,
// and returns row-major noisy A plus transposed noisy Bt for fullk arithmetic.
// The same job key and row count allow reuse of the keyed matrix tree.
// A new seed or a rewind resets every previously mutated row to zero and
// replays the requested prefix. Full results stay identical to cold replay.
// Zero-B noisy Bt is reused for the same job key, column count, certificate
// binding, and B noise seed. Noisy A is rebuilt every attempt.
// Calls through this adapter are serialized around the donor's global config;
// external direct calls to cp_noise are outside that synchronization contract.
// The pinned donor encoding requires a little-endian host; other byte orders
// fail explicitly. The optional issuer callback services control at bounded
// preparation points but never admits work; final admission stays with the caller.
PreparedInput prepare_zero_b(const Request& request, const std::function<void()>& control = {});

// Only after consuming a complete compact series. Return the keyed tree to
// zero while the GPU uses private copies. Matching narrow inputs become stale
// until prepared again. Refuse a stale stamp, other shape or partial series.
bool reset_finished_signal(std::uint64_t stamp);

// Fills noisy A from signal_a and a_noise_seed. A narrow deferred result is
// materialized from the process cache first: full signal A, zero signal Bt,
// cached noisy Bt, and a sized noisy A. Used when prepare_zero_b deferred the
// fuse, including the rare proof hit after a GPU miss path.
void fuse_noisy_a(PreparedInput& prepared);

// For a narrow deferred hit, restore only the full signal_a and return the
// noisy 16x16 CPU panel containing the original 8x16 tile. Its first row is
// tile_row rounded down to 16, and its first column is tile_col. The prepared
// shape is unchanged and signal_bt, noisy.a and noisy.bt remain empty.
// Throws std::invalid_argument on a stale cache, mismatched signal or seeds,
// non-narrow input, or an invalid tile anchor.
fullk::Input materialize_proof_panel(PreparedInput& prepared, int tile_row, int tile_col);

// Copies the process-cached full signal for this stamp and attempt. The cache
// attempt must still be that attempt; a later resume is not an earlier matrix.
// The CUDA callback uses this when the device lost a narrowed signal.
void copy_cached_signal(std::uint64_t stamp, std::uint32_t attempt,
                        std::vector<std::int8_t>& dest);

// Copies the process-cached noisy Bt for this resident stamp. The bytes do not
// change while the stamp is current.
void copy_cached_noisy_bt(std::uint64_t stamp, std::vector<std::int8_t>& dest);

// Returns a shared immutable snapshot of the ready cached noisy Bt generation.
// Readiness, nonzero stamps, the requested stamp, and expected byte length are
// checked under the existing process-cache mutex. The cache does not overwrite
// this generation while any snapshot is held; copying or packing may proceed
// without that mutex while the snapshot stays alive.
std::shared_ptr<const std::vector<std::int8_t>> snapshot_cached_noisy_bt(
    std::uint64_t stamp, std::size_t expected_bytes);

} // namespace neuro::pearl
