// SPDX-License-Identifier: MIT
#include "neuro/pearl_input.hpp"

#include "cp_noise.h"
#include "blake3.h"

#include <algorithm>
#include <array>
#include <cstddef>
#include <cstdint>
#include <mutex>
#include <stdexcept>
#include <vector>

namespace neuro::pearl {
namespace {

// The donor's mining-config selectors are process globals. This lock serializes
// calls made through this adapter; direct external cp_noise calls are outside
// its synchronization contract.
std::mutex donor_config_mutex;

void validate_request(const Request& request) {
    const int rows = request.shape.rows;
    const int cols = request.shape.cols;
    if (rows < 128 || cols < 128 || rows > fullk::max_dimension ||
        cols > fullk::max_dimension || rows % 128 != 0 || cols % 128 != 0) {
        throw std::invalid_argument("Pearl input dimensions must be multiples of 128 in [128,1024]");
    }
    if (request.header.size() != static_cast<std::size_t>(header_bytes)) {
        throw std::invalid_argument("Pearl input header must contain exactly 76 bytes");
    }
    if (request.seed.size() != static_cast<std::size_t>(attempt_seed_bytes)) {
        throw std::invalid_argument("Pearl attempt seed must contain exactly 32 bytes");
    }
    if (request.cert_version != 2 && request.cert_version != 3) {
        throw std::invalid_argument("Pearl input supports certificate versions 2 and 3 only");
    }
    if (request.tile_rows != fullk::hash_rows || request.tile_cols != fullk::hash_cols) {
        throw std::invalid_argument("Pearl input requires contiguous 8x16 transcript tiles");
    }
    if (request.attempt_index >= max_attempts) {
        throw std::invalid_argument("Pearl attempt index must be in [0,63]");
    }
}

// Pinned cp_noise.c B3_CHUNK. A K=4096 row covers four chunks; one changed byte
// offset per chunk is enough for pearl_matrix_hash_digest to rehash that row.
constexpr std::size_t digest_chunk = 1024;
static_assert(fullk::inner % digest_chunk == 0, "a signal row must cover whole digest chunks");

struct ZeroBCommitment {
    bool ready = false;
    Digest job_key{};
    std::size_t bytes = 0;
    Digest commitment{};
};

// B noise is fixed by the job key, the all-zero Bt commitment, N, and the
// certificate binding. The attempt index changes A only. Reuse the fused Bt.
struct ZeroBNoise {
    bool ready = false;
    Digest job_key{};
    int cols = 0;
    bool salted = false;
    Digest b_noise_seed{};
    std::uint64_t stamp = 0;
    std::vector<std::int8_t> noisy_bt;
};

// The donor incremental digest keeps chunk chaining values for one buffer address.
// Resuming a generation therefore mutates this storage in place. The returned
// PreparedInput still receives its own copy of the replayed signal.
struct SignalCommitment {
    bool ready = false;
    Digest job_key{};
    Digest seed{};
    int rows = 0;
    std::uint32_t attempt = 0;
    std::vector<std::int8_t> signal;
    std::vector<int> mutation_rows;
    int changed_row = -1;
    Digest row_seed{};
    Digest commitment{};
    std::uint64_t stamp = 0;
    PearlMatrixHash* hash = nullptr;

    SignalCommitment() = default;
    SignalCommitment(const SignalCommitment&) = delete;
    SignalCommitment& operator=(const SignalCommitment&) = delete;
    ~SignalCommitment() { pearl_matrix_hash_free(hash); }
};

bool same_signal(const SignalCommitment& cache, const Digest& job_key, const Digest& seed, int rows) {
    return cache.ready && cache.job_key == job_key && cache.seed == seed && cache.rows == rows;
}

void mutate_cached_row(SignalCommitment& cache, const Request& request, std::uint32_t index) {
    cache.row_seed = derive_row_seed(request.seed, index);
    if (pearl_fill_random_a_row(cache.row_seed.data(), attempt_seed_bytes, request.shape.rows,
                                fullk::inner, cache.signal.data(), &cache.changed_row) != 0 ||
        cache.changed_row < 0 || cache.changed_row >= request.shape.rows) {
        throw std::runtime_error("donor failed to mutate a zero-B A row");
    }
    cache.mutation_rows.push_back(cache.changed_row);
}

void mark_changed_row(std::vector<std::uint64_t>& dirty, int row) {
    const auto base = static_cast<std::uint64_t>(row) * static_cast<std::uint64_t>(fullk::inner);
    for (std::uint64_t offset = 0; offset < static_cast<std::uint64_t>(fullk::inner); offset += digest_chunk)
        dirty.push_back(base + offset);
}

void digest_signal(SignalCommitment& cache, const Digest& job_key, const std::uint64_t* dirty,
                   std::size_t dirty_count, bool rebuild) {
    if (rebuild && cache.hash) pearl_matrix_hash_invalidate(cache.hash);
    if (!cache.hash) cache.hash = pearl_matrix_hash_create();
    int rc = -1;
    if (cache.hash) {
        rc = pearl_matrix_hash_digest(cache.hash, cache.signal.data(), cache.signal.size(), job_key.data(),
                                      dirty, dirty_count, cache.commitment.data(), nullptr);
    }
    if (rc != 0) {
        if (cache.hash) pearl_matrix_hash_invalidate(cache.hash);
        pearl_keyed_digest_int8(cache.signal.data(), cache.signal.size(), job_key.data(),
                                cache.commitment.data());
    }
}

void replay_signal(SignalCommitment& cache, const Request& request, const Digest& job_key,
                   const Digest& seed) {
    const std::size_t bytes = static_cast<std::size_t>(request.shape.rows) * fullk::inner;
    if (cache.signal.size() != bytes) cache.signal.assign(bytes, 0);
    else std::fill(cache.signal.begin(), cache.signal.end(), 0);
    cache.mutation_rows.clear();
    cache.job_key = job_key;
    cache.seed = seed;
    cache.rows = request.shape.rows;
    cache.changed_row = -1;
    for (std::uint32_t index = 0; index <= request.attempt_index; ++index)
        mutate_cached_row(cache, request, index);
    digest_signal(cache, job_key, nullptr, 0, true);
    cache.attempt = request.attempt_index;
    cache.ready = true;
    static std::uint64_t next_signal_stamp = 1;
    cache.stamp = next_signal_stamp++;
    if (next_signal_stamp == 0) ++next_signal_stamp;
}

void resume_signal(SignalCommitment& cache, const Request& request, const Digest& job_key) {
    if (request.attempt_index == cache.attempt) return;
    std::vector<std::uint64_t> dirty;
    dirty.reserve(static_cast<std::size_t>(request.attempt_index - cache.attempt) * 4);
    for (std::uint32_t index = cache.attempt + 1; index <= request.attempt_index; ++index) {
        mutate_cached_row(cache, request, index);
        mark_changed_row(dirty, cache.changed_row);
    }
    digest_signal(cache, job_key, dirty.data(), dirty.size(), false);
    cache.attempt = request.attempt_index;
}

}  // namespace

Digest derive_row_seed(const std::vector<std::uint8_t>& root_seed, std::uint32_t index) {
    if (root_seed.size() != attempt_seed_bytes || index >= max_attempts)
        throw std::invalid_argument("row seed requires root seed32 and attempt index in [0,63]");
    Digest result{};
    if (index == 0) {
        std::copy(root_seed.begin(), root_seed.end(), result.begin());
        return result;
    }
    constexpr char domain[] = "neuro/zero-b/row-seed/v1";
    std::array<std::uint8_t, 4> counter{};
    for (unsigned i = 0; i < counter.size(); ++i)
        counter[i] = static_cast<std::uint8_t>(index >> (8 * i));
    blake3_hasher hasher;
    blake3_hasher_init(&hasher);
    blake3_hasher_update(&hasher, domain, sizeof(domain) - 1);
    blake3_hasher_update(&hasher, root_seed.data(), root_seed.size());
    blake3_hasher_update(&hasher, counter.data(), counter.size());
    blake3_hasher_finalize(&hasher, result.data(), result.size());
    return result;
}

static void fuse_noisy_a_locked(PreparedInput& result) {
    std::vector<std::uint32_t> pairs_a(static_cast<std::size_t>(fullk::inner) * 2);
    pearl_build_perm_pairs_a(result.a_noise_seed.data(), fullk::inner, fullk::rank, pairs_a.data());
    std::array<std::int8_t, fullk::rank> uniform_row{};
    std::array<std::int8_t, fullk::inner> noise_row{};
    for (int row = 0; row < result.noisy.shape.rows; ++row) {
        const std::size_t offset = static_cast<std::size_t>(row) * fullk::inner;
        pearl_fuse_noise_row_a_buf(
            row, fullk::inner, fullk::rank, result.a_noise_seed.data(), pairs_a.data(),
            result.signal_a.data() + offset, result.noisy.a.data() + offset,
            uniform_row.data(), noise_row.data());
    }
}

PreparedInput prepare_zero_b(const Request& request) {
    // All untrusted dimensions/configuration are rejected before any donor call.
    validate_request(request);
    // cp_noise's get_random_hash copies a native int32 into a byte message.
    // Its pinned encoding is little-endian; do not silently change protocol
    // inputs on a host with another byte order.
    const std::uint32_t endian_probe = 1;
    if (*reinterpret_cast<const unsigned char*>(&endian_probe) != 1) {
        throw std::runtime_error("the pinned Pearl input adapter requires a little-endian host");
    }

    PreparedInput result;
    result.noisy.shape = request.shape;
    const std::size_t a_size = static_cast<std::size_t>(request.shape.rows) * fullk::inner;
    const std::size_t bt_size = static_cast<std::size_t>(request.shape.cols) * fullk::inner;
    result.signal_bt.assign(bt_size, 0);
    result.noisy.a.resize(a_size);
    result.noisy.bt.resize(bt_size);

    std::lock_guard<std::mutex> lock(donor_config_mutex);
    // The donor default is scattered and would produce a different job key.
    // Explicitly reset every relevant selector on every valid adapter call.
    pearl_set_cutlass_fused(0);
    pearl_set_contiguous_tiles(1);
    pearl_set_contiguous_tile_shape(fullk::hash_rows, fullk::hash_cols);

    pearl_job_key(request.header.data(), header_bytes, result.job_key.data());
    Digest seed{};
    std::copy(request.seed.begin(), request.seed.end(), seed.begin());
    static SignalCommitment signal_cache;
    static ZeroBCommitment zero_b;
    if (same_signal(signal_cache, result.job_key, seed, request.shape.rows) &&
        request.attempt_index >= signal_cache.attempt) {
        resume_signal(signal_cache, request, result.job_key);
    } else {
        replay_signal(signal_cache, request, result.job_key, seed);
    }
    result.signal_a = signal_cache.signal;
    result.commitment_a = signal_cache.commitment;
    result.changed_row = signal_cache.changed_row;
    result.mutation_rows = signal_cache.mutation_rows;
    result.row_seed = signal_cache.row_seed;

    // Signal Bt is all zeros. Its commitment depends only on the job key and length.
    if (!zero_b.ready || zero_b.job_key != result.job_key || zero_b.bytes != bt_size) {
        pearl_keyed_digest_int8(result.signal_bt.data(), result.signal_bt.size(),
                                result.job_key.data(), zero_b.commitment.data());
        zero_b.job_key = result.job_key;
        zero_b.bytes = bt_size;
        zero_b.ready = true;
    }
    result.commitment_b = zero_b.commitment;
    pearl_derive_noise_seeds(result.job_key.data(), result.commitment_a.data(),
                             result.commitment_b.data(),
                             static_cast<std::uint32_t>(request.shape.rows),
                             static_cast<std::uint32_t>(request.shape.cols),
                             request.cert_version == 3,
                             result.b_noise_seed.data(), result.a_noise_seed.data());

    result.signal_stamp = signal_cache.stamp;
    if (!request.defer_a_noise) fuse_noisy_a_locked(result);

    static ZeroBNoise noise_b;
    static std::uint64_t next_bt_stamp = 1;
    const bool salted = request.cert_version == 3;
    const bool same_bt = noise_b.ready && noise_b.job_key == result.job_key &&
                         noise_b.cols == request.shape.cols && noise_b.salted == salted &&
                         noise_b.b_noise_seed == result.b_noise_seed;
    if (same_bt) {
        result.noisy.bt = noise_b.noisy_bt;
    } else {
        std::array<std::int8_t, fullk::rank> uniform_row{};
        std::array<std::int8_t, fullk::inner> noise_row{};
        std::vector<std::uint32_t> pairs_b(static_cast<std::size_t>(fullk::inner) * 2);
        pearl_build_perm_pairs_b(result.b_noise_seed.data(), fullk::inner, fullk::rank,
                                 pairs_b.data());
        for (int col = 0; col < request.shape.cols; ++col) {
            const std::size_t offset = static_cast<std::size_t>(col) * fullk::inner;
            // The real zero-B path permits a null signal row. Output is still Bt:
            // cols rows of 4096 bytes, not a K-by-N row-major matrix.
            pearl_fuse_noise_row_b_buf(
                col, fullk::inner, fullk::rank, result.b_noise_seed.data(), pairs_b.data(),
                nullptr, result.noisy.bt.data() + offset,
                uniform_row.data(), noise_row.data());
        }
        noise_b.noisy_bt = result.noisy.bt;
        noise_b.job_key = result.job_key;
        noise_b.cols = request.shape.cols;
        noise_b.salted = salted;
        noise_b.b_noise_seed = result.b_noise_seed;
        noise_b.stamp = next_bt_stamp++;
        if (next_bt_stamp == 0) ++next_bt_stamp;
        noise_b.ready = true;
    }
    result.noisy.bt_resident_stamp = noise_b.stamp;
    return result;
}

void fuse_noisy_a(PreparedInput& prepared) {
    const std::size_t a_size = static_cast<std::size_t>(prepared.noisy.shape.rows) * fullk::inner;
    if (prepared.signal_a.size() != a_size || prepared.noisy.a.size() != a_size)
        throw std::invalid_argument("fuse_noisy_a requires a sized signal and noisy A");
    std::lock_guard<std::mutex> lock(donor_config_mutex);
    pearl_set_cutlass_fused(0);
    pearl_set_contiguous_tiles(1);
    pearl_set_contiguous_tile_shape(fullk::hash_rows, fullk::hash_cols);
    fuse_noisy_a_locked(prepared);
}

}  // namespace neuro::pearl

