// SPDX-License-Identifier: MIT
#include "neuro/pearl_input.hpp"

#include "cp_noise.h"
#include "blake3.h"

#include <algorithm>
#include <array>
#include <atomic>
#include <condition_variable>
#include <cstddef>
#include <cstdint>
#include <cstring>
#include <exception>
#include <mutex>
#include <new>
#include <stdexcept>
#include <system_error>
#include <thread>
#include <utility>
#include <vector>

namespace neuro::pearl {
namespace {

// The donor's mining-config selectors are process globals. This lock serializes
// calls made through this adapter; direct external cp_noise calls are outside
// its synchronization contract.
std::mutex donor_config_mutex;

void validate_request(const Request& request) {
    if (!fullk::valid_panel(request.shape)) {
        throw std::invalid_argument("unsupported Pearl input dimensions");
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

struct BtStorage {
    std::vector<std::int8_t> bytes;
    // Live reader leases, not shared_ptr copies. The cache's acquire load
    // orders the last release before it reuses these bytes.
    std::atomic<std::size_t> readers{0};
};

// The returned snapshot shares this lease, not the storage owner. The cache
// keeps no strong lease, so an old weak_ptr cannot reopen a reused buffer.
struct BtReaderLease {
    std::shared_ptr<BtStorage> owner;
    explicit BtReaderLease(std::shared_ptr<BtStorage> value)
        : owner(std::move(value)) {
        owner->readers.fetch_add(1, std::memory_order_relaxed);
    }
    ~BtReaderLease() {
        owner->readers.fetch_sub(1, std::memory_order_release);
    }
    BtReaderLease(const BtReaderLease&) = delete;
    BtReaderLease& operator=(const BtReaderLease&) = delete;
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
    using Bytes = std::vector<std::int8_t>;
    Bytes noisy_bt;
    // Only the current generation stays in the cache. A reader can outlive it.
    std::shared_ptr<BtStorage> snapshot;
    const Bytes& bytes() const { return snapshot ? snapshot->bytes : noisy_bt; }
};

// The donor incremental digest keeps chunk chaining values for one buffer address.
// Resuming a generation therefore mutates this storage in place. The returned
// PreparedInput still receives its own copy of the replayed signal.
enum class SignalState { invalid, zero, prepared };

struct SignalCommitment {
    SignalState state = SignalState::invalid;
    bool ready() const { return state == SignalState::prepared; }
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
    return cache.ready() && cache.job_key == job_key && cache.seed == seed && cache.rows == rows;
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

extern "C" void blake3_hash_many(const std::uint8_t* const* inputs, std::size_t num_inputs,
                                  std::size_t blocks, const std::uint32_t key[8], std::uint64_t counter,
                                  bool increment_counter, std::uint8_t flags, std::uint8_t flags_start,
                                  std::uint8_t flags_end, std::uint8_t* out);

constexpr std::uint8_t keyed_hash_flag = 1u << 4;
constexpr std::uint8_t chunk_start_flag = 1u << 0;
constexpr std::uint8_t chunk_end_flag = 1u << 1;

void load_matrix_key(const Digest& key, std::uint32_t words[8]) {
    for (int i = 0; i < 8; ++i) {
        const std::size_t o = static_cast<std::size_t>(i) * 4;
        words[i] = static_cast<std::uint32_t>(key[o]) |
                   (static_cast<std::uint32_t>(key[o + 1]) << 8) |
                   (static_cast<std::uint32_t>(key[o + 2]) << 16) |
                   (static_cast<std::uint32_t>(key[o + 3]) << 24);
    }
}

void hash_chunk_span(const std::uint8_t* data, std::uint8_t* cvs, const std::uint32_t key[8],
                     std::size_t begin, std::size_t end) {
    while (begin < end) {
        std::size_t count = end - begin;
        if (count > 128) count = 128;
        const std::uint8_t* ptrs[128];
        for (std::size_t k = 0; k < count; ++k)
            ptrs[k] = data + (begin + k) * digest_chunk;
        blake3_hash_many(ptrs, count, digest_chunk / 64, key, begin, true, keyed_hash_flag,
                         chunk_start_flag, chunk_end_flag, cvs + begin * 32);
        begin += count;
    }
}

#if defined(NEURO_BTROWS58) && NEURO_BTROWS58 == 1
// Borrow only until the current 512-row block has joined. Every caller
// has private scratch space and writes a disjoint interval of whole rows.
struct BtRows {
    const std::uint8_t* seed;
    const std::uint32_t* pairs;
    std::int8_t* output;

    void fuse(std::size_t begin, std::size_t end) const noexcept {
        std::array<std::int8_t, fullk::rank> uniform{};
        std::array<std::int8_t, fullk::inner> noise{};
        for (auto col = begin; col < end; ++col)
            pearl_fuse_noise_row_b_buf(static_cast<int>(col), fullk::inner, fullk::rank,
                seed, pairs, nullptr, output + col * fullk::inner, uniform.data(), noise.data());
    }
};
#endif

// Three workers plus the caller. Eight-wide lost to this cap on the laptop,
// and the threads stay up so a full tree does not pay for thread creation.
struct ChunkSlot {
    std::mutex mu;
    std::condition_variable cv;
    const std::uint8_t* data = nullptr;
    std::uint8_t* cvs = nullptr;
    const std::uint32_t* key = nullptr;
    std::size_t begin = 0;
    std::size_t end = 0;
#if defined(NEURO_BTROWS58) && NEURO_BTROWS58 == 1
    const BtRows* bt = nullptr;
#endif
    bool go = false;
    bool done = false;
};

struct ChunkPool {
    ChunkSlot slot[3]{};
    int n = 0;

    static void run(ChunkSlot* input) {
        auto& slot = *input;
        std::unique_lock<std::mutex> lock(slot.mu);
        for (;;) {
            slot.cv.wait(lock, [&] { return slot.go; });
            slot.go = false;
            const auto begin = slot.begin;
            const auto end = slot.end;
#if defined(NEURO_BTROWS58) && NEURO_BTROWS58 == 1
            if (const auto* bt = std::exchange(slot.bt, nullptr)) {
                lock.unlock();
                bt->fuse(begin, end);
            } else
#endif
            {
                const auto* data = slot.data;
                auto* cvs = slot.cvs;
                const auto* key = slot.key;
                lock.unlock();
                hash_chunk_span(data, cvs, key, begin, end);
            }
            lock.lock();
            slot.done = true;
            slot.cv.notify_one();
        }
    }

    ChunkPool() {
        const auto cores = std::min(4u, std::thread::hardware_concurrency());
        for (unsigned i = 1; i < cores; ++i) {
            // Keep already running slots alive if the host cannot start another.
            std::thread worker;
            try {
                worker = std::thread(run, &slot[n]);
            } catch (const std::system_error&) {
                break;
            } catch (const std::bad_alloc&) {
                break;
            }
            worker.detach();
            ++n;
        }
    }
};

ChunkPool& chunk_pool() {
    // Leaked for the process lifetime. Joining at exit races the detached workers.
    static auto* pool = new ChunkPool();
    return *pool;
}

#if defined(NEURO_BTROWS58) && NEURO_BTROWS58 == 1
void fuse_bt_blocks(ChunkPool& pool, const BtRows& rows, std::size_t cols,
                    const std::function<void()>& control) {
    const auto parts = static_cast<std::size_t>(pool.n) + 1;
    const auto wait = [&](int count) {
        for (int i = 0; i < count; ++i) {
            auto& slot = pool.slot[i];
            std::unique_lock<std::mutex> lock(slot.mu);
            slot.cv.wait(lock, [&] { return slot.done; });
        }
    };
    for (std::size_t first = 0; first < cols; first += 512) {
        // Only the issuer services HOLD, with no pending writes to the cache.
        if (control) control();
        const auto count = std::min<std::size_t>(512, cols - first);
        int started = 0;
        try {
            for (; started < pool.n; ++started) {
                auto& slot = pool.slot[started];
                std::lock_guard<std::mutex> lock(slot.mu);
                slot.bt = &rows;
                slot.begin = first + count * started / parts;
                slot.end = first + count * (started + 1) / parts;
                slot.done = false;
                slot.go = true;
                slot.cv.notify_one();
            }
        } catch (...) {
            wait(started);
            throw;
        }
        rows.fuse(first + count * pool.n / parts, first + count);
        wait(started);
    }
}
#endif

int rebuild_signal_wide(SignalCommitment& cache, const Digest& job_key,
                        const std::function<void()>& control) {
    const std::size_t bytes = cache.signal.size();
    if (bytes < digest_chunk * 512 || bytes % digest_chunk != 0) return -1;
    const std::size_t chunks = bytes / digest_chunk;
    std::vector<std::uint8_t> cvs(chunks * 32);
    std::uint32_t key[8];
    load_matrix_key(job_key, key);
    const std::uint8_t* data = reinterpret_cast<const std::uint8_t*>(cache.signal.data());
    ChunkPool& pool = chunk_pool();
    const int workers = pool.n;
    const int parts = workers + 1;
    std::size_t base = chunks / static_cast<std::size_t>(parts);
    std::size_t rem = chunks % static_cast<std::size_t>(parts);
    std::size_t cursor = 0;
    for (int i = 0; i < workers; ++i) {
        const std::size_t count = base + (static_cast<std::size_t>(i) < rem ? 1 : 0);
        ChunkSlot& slot = pool.slot[i];
        std::lock_guard<std::mutex> lock(slot.mu);
        slot.data = data;
        slot.cvs = cvs.data();
        slot.key = key;
        slot.begin = cursor;
        slot.end = cursor + count;
        cursor = slot.end;
        slot.done = false;
        slot.go = true;
        slot.cv.notify_one();
    }
    hash_chunk_span(data, cvs.data(), key, cursor, chunks);
    std::exception_ptr control_error;
    for (int i = 0; i < workers; ++i) {
        ChunkSlot& slot = pool.slot[i];
        {
            std::unique_lock<std::mutex> lock(slot.mu);
            slot.cv.wait(lock, [&] { return slot.done; });
        }
        if (control && !control_error) {
            try { control(); }
            catch (...) { control_error = std::current_exception(); }
        }
    }
    if (control_error) std::rethrow_exception(control_error);
    if (!cache.hash) cache.hash = pearl_matrix_hash_create();
    if (!cache.hash) return -1;
    return pearl_matrix_hash_from_cvs(cache.hash, cache.signal.data(), bytes, job_key.data(),
                                      cvs.data(), cache.commitment.data());
}

void digest_signal(SignalCommitment& cache, const Digest& job_key, const std::uint64_t* dirty,
                   std::size_t dirty_count, bool rebuild, const std::function<void()>& control = {}) {
    int rc = -1;
    if (rebuild) {
        if (cache.hash) pearl_matrix_hash_invalidate(cache.hash);
        rc = rebuild_signal_wide(cache, job_key, control);
    }
    if (rc != 0) {
        if (!cache.hash) cache.hash = pearl_matrix_hash_create();
        if (cache.hash) {
            rc = pearl_matrix_hash_digest(cache.hash, cache.signal.data(), cache.signal.size(),
                                          job_key.data(), dirty, dirty_count, cache.commitment.data(),
                                          nullptr);
        }
    }
    if (rc != 0) {
        pearl_matrix_hash_free(cache.hash);
        cache.hash = nullptr;
        pearl_keyed_digest_int8(cache.signal.data(), cache.signal.size(), job_key.data(),
                                cache.commitment.data());
    }
}

bool valid_mutations(const SignalCommitment& cache) {
    return cache.ready() && cache.attempt < max_attempts &&
        cache.mutation_rows.size() == cache.attempt + 1 &&
        std::all_of(cache.mutation_rows.begin(), cache.mutation_rows.end(),
                    [&](int row) { return row >= 0 && row < cache.rows; });
}

void clear_mutations(SignalCommitment& cache, std::vector<std::uint64_t>& dirty) {
    for (const int row : cache.mutation_rows) {
        std::fill_n(cache.signal.data() + static_cast<std::size_t>(row) * fullk::inner,
                    fullk::inner, std::int8_t{0});
        mark_changed_row(dirty, row);
    }
    cache.mutation_rows.clear();
}

// The caller must invalidate its stamp before a callback can interrupt
// the fill. Even a full-sized buffer can be left by the last callback.
void zero_with_control(std::vector<std::int8_t>& bytes, std::size_t size,
                       const std::function<void()>& control) {
    bytes.clear();
    bytes.reserve(size);
    constexpr std::size_t chunk = 256 * 1024;
    while (bytes.size() < size) {
        bytes.insert(bytes.end(), std::min(chunk, size - bytes.size()), 0);
        control();
    }
}

void replay_signal(SignalCommitment& cache, const Request& request, const Digest& job_key,
                   const Digest& seed, const std::function<void()>& control = {}) {
    const std::size_t bytes = static_cast<std::size_t>(request.shape.rows) * fullk::inner;
    const bool incremental = cache.hash && cache.job_key == job_key &&
        cache.rows == request.shape.rows && cache.signal.size() == bytes &&
        (cache.state == SignalState::zero || valid_mutations(cache));
    std::vector<std::uint64_t> dirty;
    cache.state = SignalState::invalid;  // A failed mutation must force a cold replay.
    if (incremental) {
        // All other rows are still zero. The donor deduplicates old/new chunk
        // offsets, including collisions, after the last write to each row.
        dirty.reserve((cache.mutation_rows.size() + request.attempt_index + 1) *
                      (fullk::inner / digest_chunk));
        clear_mutations(cache, dirty);
    } else {
        if (control)
            zero_with_control(cache.signal, bytes, control);
        else
            cache.signal.assign(bytes, 0);
        cache.mutation_rows.clear();
    }
    cache.job_key = job_key;
    cache.seed = seed;
    cache.rows = request.shape.rows;
    cache.changed_row = -1;
    for (std::uint32_t index = 0; index <= request.attempt_index; ++index) {
        mutate_cached_row(cache, request, index);
        if (incremental) mark_changed_row(dirty, cache.changed_row);
    }
    digest_signal(cache, job_key, dirty.data(), dirty.size(), !incremental, control);
    cache.attempt = request.attempt_index;
    cache.state = SignalState::prepared;
    static std::uint64_t next_signal_stamp = 1;
    cache.stamp = next_signal_stamp++;
    if (next_signal_stamp == 0) ++next_signal_stamp;
}

void resume_signal(SignalCommitment& cache, const Request& request, const Digest& job_key,
                   const std::function<void()>& control = {}) {
    if (request.attempt_index == cache.attempt) return;
    std::vector<std::uint64_t> dirty;
    dirty.reserve(static_cast<std::size_t>(request.attempt_index - cache.attempt) *
                  (fullk::inner / digest_chunk));
    cache.state = SignalState::invalid;
    for (std::uint32_t index = cache.attempt + 1; index <= request.attempt_index; ++index) {
        mutate_cached_row(cache, request, index);
        mark_changed_row(dirty, cache.changed_row);
    }
    digest_signal(cache, job_key, dirty.data(), dirty.size(), false, control);
    cache.attempt = request.attempt_index;
    cache.state = SignalState::prepared;
}

// Function-local so the donor hash tree is not constructed before main and is
// destroyed with the other process-local adapter state.
struct ProcessCache {
    SignalCommitment signal;
    ZeroBCommitment zero_b;
    ZeroBNoise noise_b;
    std::uint64_t next_bt_stamp = 1;
};

ProcessCache& process_cache() {
    static ProcessCache cache;
    return cache;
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

static void fuse_noisy_a_locked(const PreparedInput& result, fullk::Input& output, int first_row) {
    std::vector<std::uint32_t> pairs_a(static_cast<std::size_t>(fullk::inner) * 2);
    pearl_build_perm_pairs_a(result.a_noise_seed.data(), fullk::inner, fullk::rank, pairs_a.data());
    std::array<std::int8_t, fullk::rank> uniform_row{};
    std::array<std::int8_t, fullk::inner> noise_row{};
    for (int local = 0; local < output.shape.rows; ++local) {
        const int row = first_row + local;
        pearl_fuse_noise_row_a_buf(
            row, fullk::inner, fullk::rank, result.a_noise_seed.data(), pairs_a.data(),
            result.signal_a.data() + static_cast<std::size_t>(row) * fullk::inner,
            output.a.data() + static_cast<std::size_t>(local) * fullk::inner,
            uniform_row.data(), noise_row.data());
    }
}

bool reset_finished_signal(std::uint64_t stamp) {
    std::lock_guard<std::mutex> lock(donor_config_mutex);
    auto& cache = process_cache().signal;
    if (!stamp || stamp != cache.stamp || !cache.hash || cache.rows != 1536 ||
        cache.attempt != max_attempts - 1 || !valid_mutations(cache) ||
        cache.signal.size() != static_cast<std::size_t>(cache.rows) * fullk::inner)
        return false;

    std::vector<std::uint64_t> dirty;
    dirty.reserve(max_attempts * (fullk::inner / digest_chunk));
    cache.state = SignalState::invalid;
    cache.stamp = 0;
    clear_mutations(cache, dirty);
    digest_signal(cache, cache.job_key, dirty.data(), dirty.size(), false);
    // A donor allocation failure leaves no reusable tree. A cold replay
    // remains safe even if clearing or hashing the old rows failed.
    if (cache.hash) cache.state = SignalState::zero;
    return true;
}

PreparedInput prepare_zero_b(const Request& request, const std::function<void()>& control) {
    // All untrusted dimensions/configuration are rejected before any donor call.
    validate_request(request);
    // cp_noise's get_random_hash copies a native int32 into a byte message.
    // Its pinned encoding is little-endian; do not silently change protocol
    // inputs on a host with another byte order.
    const std::uint32_t endian_probe = 1;
    if (*reinterpret_cast<const unsigned char*>(&endian_probe) != 1) {
        throw std::runtime_error("the pinned Pearl input adapter requires a little-endian host");
    }

    if (request.narrow_deferred && !request.defer_a_noise) {
        throw std::invalid_argument("narrow_deferred requires defer_a_noise");
    }
    const bool narrow = request.narrow_deferred;

    PreparedInput result;
    result.noisy.shape = request.shape;
    const std::size_t a_size = static_cast<std::size_t>(request.shape.rows) * fullk::inner;
    const std::size_t bt_size = static_cast<std::size_t>(request.shape.cols) * fullk::inner;
    // The default path returns every matrix. The narrow path leaves them empty
    // so a steady CUDA attempt does not allocate or copy 4 MiB four times.
    if (!narrow) {
        result.signal_bt.assign(bt_size, 0);
        result.noisy.a.resize(a_size);
        result.noisy.bt.resize(bt_size);
    }

    std::lock_guard<std::mutex> lock(donor_config_mutex);
    // The donor default is scattered and would produce a different job key.
    // Explicitly reset every relevant selector on every valid adapter call.
    pearl_set_cutlass_fused(0);
    pearl_set_contiguous_tiles(1);
    pearl_set_contiguous_tile_shape(fullk::hash_rows, fullk::hash_cols);

    pearl_job_key(request.header.data(), header_bytes, result.job_key.data());
    if (control) control();
    Digest seed{};
    std::copy(request.seed.begin(), request.seed.end(), seed.begin());
    auto& signal_cache = process_cache().signal;
    auto& zero_b = process_cache().zero_b;
    const bool resumable = same_signal(signal_cache, result.job_key, seed, request.shape.rows) &&
                           request.attempt_index >= signal_cache.attempt;
    const std::uint32_t prior_attempt = resumable ? signal_cache.attempt : 0;
    if (resumable) {
        resume_signal(signal_cache, request, result.job_key, control);
    } else {
        replay_signal(signal_cache, request, result.job_key, seed, control);
    }
    if (!narrow) {
        result.signal_a = signal_cache.signal;
    } else if ((!resumable && request.attempt_index == 0) ||
               (resumable && request.attempt_index == prior_attempt + 1)) {
        const int row = signal_cache.changed_row;
        if (row < 0 || row >= request.shape.rows)
            throw std::runtime_error("narrow signal row is outside the matrix");
        const auto* src = signal_cache.signal.data() + static_cast<std::size_t>(row) * fullk::inner;
        result.signal_a.assign(src, src + fullk::inner);
    } else if (resumable && request.attempt_index == prior_attempt) {
        // The device already has this attempt, or it will reload the cache.
    } else {
        result.signal_a = signal_cache.signal;
    }
    result.commitment_a = signal_cache.commitment;
    result.changed_row = signal_cache.changed_row;
    result.mutation_rows = signal_cache.mutation_rows;
    result.row_seed = signal_cache.row_seed;
    if (control) control();

    // Signal Bt is all zeros. Its commitment depends only on the job key and length.
    if (!zero_b.ready || zero_b.job_key != result.job_key || zero_b.bytes != bt_size) {
        if (narrow && fullk::compact_panel(request.shape)) {
            // Each row spans whole donor chunks. Stream exactly 20 MiB of
            // zeros without building a second matrix or padding the tree.
            static constexpr std::array<std::uint8_t, 64 * 1024> zeros{};
            blake3_hasher hasher;
            blake3_hasher_init_keyed(&hasher, result.job_key.data());
            std::size_t hashed = 0;
            constexpr std::size_t control_step = 256 * 1024;
            for (std::size_t left = bt_size; left;) {
                const auto count = std::min(left, zeros.size());
                blake3_hasher_update(&hasher, zeros.data(), count);
                left -= count;
                hashed += count;
                if (control && hashed % control_step == 0) control();
            }
            if (control && hashed % control_step != 0) control();
            blake3_hasher_finalize(&hasher, zero_b.commitment.data(), zero_b.commitment.size());
        } else {
            std::vector<std::int8_t> zeros;
            const std::int8_t* zero_bytes = result.signal_bt.data();
            std::size_t zero_count = result.signal_bt.size();
            if (zero_count != bt_size) {
                zeros.assign(bt_size, 0);
                zero_bytes = zeros.data();
                zero_count = bt_size;
            }
            pearl_keyed_digest_int8(zero_bytes, zero_count, result.job_key.data(),
                                    zero_b.commitment.data());
        }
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
    result.signal_attempt = request.attempt_index;
    if (!request.defer_a_noise) fuse_noisy_a_locked(result, result.noisy, 0);

    auto& noise_b = process_cache().noise_b;
    auto& next_bt_stamp = process_cache().next_bt_stamp;
    const bool salted = request.cert_version == 3;
    const bool same_bt = noise_b.ready && noise_b.job_key == result.job_key &&
                         noise_b.cols == request.shape.cols && noise_b.salted == salted &&
                         noise_b.b_noise_seed == result.b_noise_seed;
    if (!same_bt) {
        if (control) control();
        // A failed scratch allocation must leave the previous stamp's bytes intact.
        std::vector<std::uint32_t> pairs_b(static_cast<std::size_t>(fullk::inner) * 2);
        // Keep the original single fill without a controller. During a
        // controlled fill the old stamp must be invalid before any callback.
        auto& bytes = noise_b.noisy_bt;
        // donor_config_mutex excludes new leases. A zero count pairs with
        // the last lease's release, even if old weak handles still exist.
        if (noise_b.snapshot && noise_b.snapshot->readers.load(std::memory_order_acquire) == 0) {
            bytes.swap(noise_b.snapshot->bytes);
            noise_b.snapshot.reset();
        }
        // Reserve before invalidation, without copying a differently sized
        // matrix. A moved-out generation needs the same bounded fill as a resize.
        std::vector<std::int8_t> replacement;
        const bool grow = control && bytes.capacity() < bt_size;
        if (grow) replacement.reserve(bt_size);
        if (!control && bytes.size() != bt_size) bytes.assign(bt_size, 0);
        noise_b.ready = false;
        noise_b.snapshot.reset();
        if (grow) bytes.swap(replacement);
        if (bytes.size() != bt_size) {
            zero_with_control(bytes, bt_size, control);
        }
        pearl_build_perm_pairs_b(result.b_noise_seed.data(), fullk::inner, fullk::rank,
                                 pairs_b.data());
#if defined(NEURO_BTROWS58) && NEURO_BTROWS58 == 1
        if (narrow && fullk::compact_panel(request.shape) && chunk_pool().n > 0) {
            fuse_bt_blocks(chunk_pool(), {result.b_noise_seed.data(), pairs_b.data(), bytes.data()},
                           request.shape.cols, control);
        } else
#endif
        {
            std::array<std::int8_t, fullk::rank> uniform_row{};
            std::array<std::int8_t, fullk::inner> noise_row{};
            for (int col = 0; col < request.shape.cols; ++col) {
                if (control && col % 512 == 0) control();
                const std::size_t offset = static_cast<std::size_t>(col) * fullk::inner;
                // The real zero-B path permits a null signal row. Output is still Bt:
                // cols rows of 4096 bytes, not a K-by-N row-major matrix.
                pearl_fuse_noise_row_b_buf(
                    col, fullk::inner, fullk::rank, result.b_noise_seed.data(), pairs_b.data(),
                    nullptr, noise_b.noisy_bt.data() + offset,
                    uniform_row.data(), noise_row.data());
            }
        }
        noise_b.job_key = result.job_key;
        noise_b.cols = request.shape.cols;
        noise_b.salted = salted;
        noise_b.b_noise_seed = result.b_noise_seed;
        noise_b.stamp = next_bt_stamp++;
        if (next_bt_stamp == 0) ++next_bt_stamp;
        noise_b.ready = true;
    }
    if (!narrow) result.noisy.bt = noise_b.bytes();
    result.noisy.bt_resident_stamp = noise_b.stamp;
    return result;
}

namespace {

void materialize_locked(PreparedInput& prepared) {
    const std::size_t a_size = static_cast<std::size_t>(prepared.noisy.shape.rows) * fullk::inner;
    const std::size_t bt_size = static_cast<std::size_t>(prepared.noisy.shape.cols) * fullk::inner;
    const bool need_signal = prepared.signal_a.size() != a_size;
    const bool need_bt_signal = prepared.signal_bt.size() != bt_size;
    const bool need_bt = prepared.noisy.bt.size() != bt_size;
    const bool need_noisy_a = prepared.noisy.a.size() != a_size;
    if (!need_signal && !need_bt_signal && !need_bt && !need_noisy_a) return;
    auto& cache = process_cache();
    if (need_signal) {
        // The stamp survives resume, so the attempt has to match too. A later
        // attempt's matrix must not be fused into an earlier proof.
        if (!cache.signal.ready() || cache.signal.stamp != prepared.signal_stamp ||
            cache.signal.attempt != prepared.signal_attempt ||
            cache.signal.signal.size() != a_size) {
            throw std::invalid_argument("deferred signal is not in the process cache");
        }
        prepared.signal_a = cache.signal.signal;
    }
    if (need_bt_signal) prepared.signal_bt.assign(bt_size, 0);
    if (need_bt) {
        if (!cache.noise_b.ready || cache.noise_b.stamp != prepared.noisy.bt_resident_stamp ||
            cache.noise_b.bytes().size() != bt_size) {
            throw std::invalid_argument("deferred noisy Bt is not in the process cache");
        }
        prepared.noisy.bt = cache.noise_b.bytes();
    }
    if (need_noisy_a) prepared.noisy.a.resize(a_size);
}

}  // namespace

void fuse_noisy_a(PreparedInput& prepared) {
    std::lock_guard<std::mutex> lock(donor_config_mutex);
    materialize_locked(prepared);
    const std::size_t a_size = static_cast<std::size_t>(prepared.noisy.shape.rows) * fullk::inner;
    if (prepared.signal_a.size() != a_size || prepared.noisy.a.size() != a_size)
        throw std::invalid_argument("fuse_noisy_a requires a sized signal and noisy A");
    pearl_set_cutlass_fused(0);
    pearl_set_contiguous_tiles(1);
    pearl_set_contiguous_tile_shape(fullk::hash_rows, fullk::hash_cols);
    fuse_noisy_a_locked(prepared, prepared.noisy, 0);
}

fullk::Input materialize_proof_panel(PreparedInput& prepared, int tile_row, int tile_col) {
    std::lock_guard<std::mutex> lock(donor_config_mutex);
    const auto shape = prepared.noisy.shape;
    if (!fullk::valid_panel(shape) || tile_row < 0 || tile_row >= shape.rows ||
        tile_col < 0 || tile_col >= shape.cols || tile_row % fullk::hash_rows != 0 ||
        tile_col % fullk::hash_cols != 0)
        throw std::invalid_argument("invalid proof panel shape or tile anchor");
    if (!prepared.signal_bt.empty() || !prepared.noisy.a.empty() || !prepared.noisy.bt.empty() ||
        !prepared.noisy.signal_a.empty())
        throw std::invalid_argument("proof panel requires a narrow deferred input");

    const auto& cache = process_cache();
    const auto& a = cache.signal;
    const auto& b = cache.zero_b;
    const auto& bt = cache.noise_b;
    const auto a_size = static_cast<std::size_t>(shape.rows) * fullk::inner;
    const auto bt_size = static_cast<std::size_t>(shape.cols) * fullk::inner;
    // Even a full replay upload is only valid for the current attempt.
    if (!a.ready() || !prepared.signal_stamp || a.stamp != prepared.signal_stamp ||
        a.attempt != prepared.signal_attempt || a.rows != shape.rows || a.signal.size() != a_size ||
        a.job_key != prepared.job_key || a.commitment != prepared.commitment_a ||
        a.row_seed != prepared.row_seed || a.mutation_rows != prepared.mutation_rows ||
        a.changed_row != prepared.changed_row || a.changed_row < 0 || a.changed_row >= shape.rows)
        throw std::invalid_argument("proof panel signal differs from the current attempt");
    if (!b.ready || b.job_key != prepared.job_key || b.bytes != bt_size ||
        b.commitment != prepared.commitment_b || !bt.ready || !prepared.noisy.bt_resident_stamp ||
        bt.stamp != prepared.noisy.bt_resident_stamp || bt.job_key != prepared.job_key ||
        bt.cols != shape.cols || bt.bytes().size() != bt_size || bt.b_noise_seed != prepared.b_noise_seed)
        throw std::invalid_argument("proof panel Bt differs from the current job");

    if (!prepared.signal_a.empty()) {
        const bool single_row = prepared.signal_a.size() == fullk::inner;
        const auto offset = single_row ? static_cast<std::size_t>(a.changed_row) * fullk::inner : 0;
        if ((!single_row && prepared.signal_a.size() != a_size) ||
            !std::equal(prepared.signal_a.begin(), prepared.signal_a.end(), a.signal.data() + offset))
            throw std::invalid_argument("proof panel A bytes differ from the current attempt");
    }

    Digest b_seed{}, a_seed{};
    pearl_derive_noise_seeds(a.job_key.data(), a.commitment.data(), b.commitment.data(),
                             static_cast<std::uint32_t>(shape.rows), static_cast<std::uint32_t>(shape.cols),
                             bt.salted, b_seed.data(), a_seed.data());
    if (a_seed != prepared.a_noise_seed || b_seed != prepared.b_noise_seed)
        throw std::invalid_argument("proof panel noise seeds differ from the current job");

    fullk::Input panel{};
    panel.shape = {16, 16};
    panel.a.resize(static_cast<std::size_t>(panel.shape.rows) * fullk::inner);
    const auto* start = bt.bytes().data() + static_cast<std::size_t>(tile_col) * fullk::inner;
    panel.bt.assign(start, start + static_cast<std::size_t>(panel.shape.cols) * fullk::inner);
    if (prepared.signal_a.size() != a_size) prepared.signal_a = a.signal;
    pearl_set_cutlass_fused(0);
    pearl_set_contiguous_tiles(1);
    pearl_set_contiguous_tile_shape(fullk::hash_rows, fullk::hash_cols);
    fuse_noisy_a_locked(prepared, panel, tile_row / 16 * 16);
    return panel;
}

void copy_cached_signal(std::uint64_t stamp, std::uint32_t attempt, std::vector<std::int8_t>& dest) {
    std::lock_guard<std::mutex> lock(donor_config_mutex);
    const auto& signal = process_cache().signal;
    if (!signal.ready() || signal.stamp != stamp || signal.attempt != attempt || signal.signal.empty())
        throw std::invalid_argument("deferred signal is not in the process cache");
    dest = signal.signal;
}

namespace {
ZeroBNoise& checked_bt_locked(std::uint64_t stamp) {
    auto& bt = process_cache().noise_b;
    if (!stamp || !bt.ready || bt.stamp != stamp || bt.bytes().empty())
        throw std::invalid_argument("deferred noisy Bt is not in the process cache");
    return bt;
}
} // namespace

void copy_cached_noisy_bt(std::uint64_t stamp, std::vector<std::int8_t>& dest) {
    std::lock_guard<std::mutex> lock(donor_config_mutex);
    dest = checked_bt_locked(stamp).bytes();
}

std::shared_ptr<const std::vector<std::int8_t>> snapshot_cached_noisy_bt(
    std::uint64_t stamp, std::size_t expected_bytes) {
    std::lock_guard<std::mutex> lock(donor_config_mutex);
    auto& bt = checked_bt_locked(stamp);
    if (bt.bytes().size() != expected_bytes)
        throw std::invalid_argument("cached noisy Bt does not match the bounded shape");
    if (!bt.snapshot) {
        bt.snapshot = std::make_shared<BtStorage>();
        bt.snapshot->bytes.swap(bt.noisy_bt);
    }
    auto lease = std::make_shared<BtReaderLease>(bt.snapshot);
    return std::shared_ptr<const ZeroBNoise::Bytes>(lease, &bt.snapshot->bytes);
}

}  // namespace neuro::pearl
