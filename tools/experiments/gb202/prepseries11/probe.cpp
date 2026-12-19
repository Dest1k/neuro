// SPDX-License-Identifier: MIT
// Linux CPU-only instrumentation of stock compact narrow deferred preparation.
#include "neuro/pearl_input.hpp"
#include "fixtures/pearl_golden.hpp"
#include "cp_noise.h"
#include "blake3.h"

#include <algorithm>
#include <array>
#include <chrono>
#include <cstdint>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <set>
#include <stdexcept>
#include <string>
#include <type_traits>
#include <vector>

namespace {
namespace fs = std::filesystem;
using Clock = std::chrono::steady_clock;
using neuro::pearl::Digest;
using neuro::pearl::PreparedInput;
using neuro::pearl::Request;
std::size_t checks = 0;

void require(bool condition, const std::string& message) {
    if (!condition) throw std::runtime_error(message);
    ++checks;
}

std::uint64_t ns(Clock::time_point begin) {
    return static_cast<std::uint64_t>(
        std::chrono::duration_cast<std::chrono::nanoseconds>(Clock::now() - begin).count());
}

struct Metrics {
    std::uint64_t row_calls = 0, row_ns = 0;
    std::uint64_t digest_calls = 0, digest_ns = 0, dirty = 0, rehashed = 0;
    std::uint64_t from_cvs_calls = 0, from_cvs_ns = 0;
    std::uint64_t hash_many_calls = 0, hash_many_inputs = 0, hash_many_ns = 0;
    std::uint64_t job_key_calls = 0, job_key_ns = 0;
    std::uint64_t derive_calls = 0, derive_ns = 0;
    std::uint64_t keyed_calls = 0, keyed_ns = 0;
    std::uint64_t b_pairs_calls = 0, b_pairs_ns = 0;
    std::uint64_t b_fuse_calls = 0, b_fuse_ns = 0;
};
thread_local Metrics* active = nullptr;
bool zero_cv_enabled = false;
bool zero_cv_ready = false;
Digest zero_cv_key{};
std::vector<std::uint8_t> zero_cvs;
std::uint64_t zero_cv_resets = 0;
std::uint64_t zero_cv_failures = 0;

template<class F> decltype(auto) observe(std::uint64_t& calls, std::uint64_t& elapsed, F&& action) {
    const auto begin = Clock::now();
    ++calls;
    if constexpr (std::is_void_v<decltype(action())>) {
        action();
        elapsed += ns(begin);
        return;
    } else {
        auto result = action();
        elapsed += ns(begin);
        return result;
    }
}

std::string hex(const std::uint8_t* data, std::size_t size) {
    static constexpr char digits[] = "0123456789abcdef";
    std::string out(size * 2, '0');
    for (std::size_t i = 0; i < size; ++i) {
        out[2 * i] = digits[data[i] >> 4];
        out[2 * i + 1] = digits[data[i] & 15];
    }
    return out;
}

std::string digest_bytes(const std::vector<std::int8_t>& bytes) {
    Digest digest{};
    blake3_hasher hasher;
    blake3_hasher_init(&hasher);
    blake3_hasher_update(&hasher, bytes.data(), bytes.size());
    blake3_hasher_finalize(&hasher, digest.data(), digest.size());
    return hex(digest.data(), digest.size());
}

std::string cached_signal(const PreparedInput& prepared) {
    std::vector<std::int8_t> bytes;
    neuro::pearl::copy_cached_signal(prepared.signal_stamp, prepared.signal_attempt, bytes);
    return digest_bytes(bytes);
}

std::string cached_bt(const PreparedInput& prepared) {
    std::vector<std::int8_t> bytes;
    neuro::pearl::copy_cached_noisy_bt(prepared.noisy.bt_resident_stamp, bytes);
    return digest_bytes(bytes);
}

std::string fingerprint(const PreparedInput& prepared) {
    Digest digest{};
    blake3_hasher hasher;
    blake3_hasher_init(&hasher);
    const auto add = [&](const void* data, std::size_t size) {
        blake3_hasher_update(&hasher, data, size);
    };
    const auto scalar = [&](const auto& value) { add(&value, sizeof(value)); };
    for (const auto* value : {&prepared.job_key, &prepared.commitment_a, &prepared.commitment_b,
                              &prepared.a_noise_seed, &prepared.b_noise_seed, &prepared.row_seed})
        add(value->data(), value->size());
    scalar(prepared.noisy.shape.rows);
    scalar(prepared.noisy.shape.cols);
    scalar(prepared.changed_row);
    scalar(prepared.signal_stamp);
    scalar(prepared.signal_attempt);
    scalar(prepared.noisy.bt_resident_stamp);
    for (const auto* bytes : {&prepared.signal_a, &prepared.signal_bt, &prepared.noisy.a, &prepared.noisy.bt}) {
        const std::size_t size = bytes->size();
        scalar(size);
        if (size) add(bytes->data(), size);
    }
    const std::size_t rows = prepared.mutation_rows.size();
    scalar(rows);
    if (rows) add(prepared.mutation_rows.data(), rows * sizeof(prepared.mutation_rows[0]));
    blake3_hasher_finalize(&hasher, digest.data(), digest.size());
    return hex(digest.data(), digest.size());
}

struct Sample {
    std::uint32_t series = 0, index = 0, duplicates = 0;
    std::string kind;
    std::uint64_t total_ns = 0;
    Metrics io;
    std::string result, cache_a, cache_b;
};

Request make_request() {
    const auto& fixture = neuro::pearl_golden::fixtures.back();
    Request request;
    request.shape = {1536, 5120};
    request.cert_version = 3;
    request.header.assign(fixture.header.begin(), fixture.header.end());
    request.defer_a_noise = request.narrow_deferred = true;
    return request;
}

void verify_cache(const Request& request, const PreparedInput& prepared) {
    std::vector<std::int8_t> expected(
        static_cast<std::size_t>(request.shape.rows) * neuro::fullk::inner, 0);
    for (std::uint32_t index = 0; index <= request.attempt_index; ++index) {
        const auto seed = neuro::pearl::derive_row_seed(request.seed, index);
        int row = -1;
        require(pearl_fill_random_a_row(seed.data(), seed.size(), request.shape.rows,
                                       neuro::fullk::inner, expected.data(), &row) == 0,
                "independent row generation failed");
        require(row == prepared.mutation_rows[index], "cached mutation row differs from independent input");
    }
    std::vector<std::int8_t> actual;
    neuro::pearl::copy_cached_signal(prepared.signal_stamp, prepared.signal_attempt, actual);
    require(actual == expected, "cached full signal differs from independent replay");
    Digest commitment{};
    pearl_keyed_digest_int8(expected.data(), expected.size(), prepared.job_key.data(), commitment.data());
    require(commitment == prepared.commitment_a, "commitment differs from independent full signal digest");
}

void write_csv(std::ostream& out, const std::string& run, const std::string& mode, const Sample& sample) {
    const auto& m = sample.io;
    out << run << ',' << mode << ',' << sample.series << ',' << sample.index << ',' << sample.kind << ','
        << sample.duplicates << ',' << sample.total_ns << ','
        << m.row_calls << ',' << m.row_ns << ',' << m.digest_calls << ',' << m.digest_ns << ','
        << m.dirty << ',' << m.rehashed << ',' << m.from_cvs_calls << ',' << m.from_cvs_ns << ','
        << m.hash_many_calls << ',' << m.hash_many_inputs << ',' << m.hash_many_ns << ','
        << m.job_key_calls << ',' << m.job_key_ns << ',' << m.derive_calls << ',' << m.derive_ns << ','
        << m.keyed_calls << ',' << m.keyed_ns << ',' << m.b_pairs_calls << ',' << m.b_pairs_ns << ','
        << m.b_fuse_calls << ',' << m.b_fuse_ns << ','
        << sample.result << ',' << sample.cache_a << ',' << sample.cache_b << '\n';
}

void run(const fs::path& root, std::uint32_t series_count, bool candidate) {
    zero_cv_enabled = candidate;
    if (!fs::exists(root)) fs::create_directories(root);
    require(fs::is_directory(root) && fs::is_empty(root), "experiment directory is not empty");
    std::ofstream csv(root / "samples.csv");
    require(static_cast<bool>(csv), "cannot create samples CSV");
    csv << "run,mode,series,index,kind,duplicates,total_ns,row_calls,row_ns,digest_calls,digest_ns,"
           "dirty,rehashed,from_cvs_calls,from_cvs_ns,hash_many_calls,hash_many_inputs,hash_many_ns,"
           "job_key_calls,job_key_ns,derive_calls,derive_ns,keyed_calls,keyed_ns,"
           "b_pairs_calls,b_pairs_ns,b_fuse_calls,b_fuse_ns,result,cache_a,cache_b\n";
    const auto& fixture = neuro::pearl_golden::fixtures.back();
    const std::vector<std::uint8_t> root_seed(fixture.seed.begin(), fixture.seed.end());
    auto request = make_request();
    std::uint64_t previous_stamp = 0, bt_stamp = 0;
    Digest commitment_b{};
    std::uint64_t duplicate_total = 0;
    for (std::uint32_t series = 0; series < series_count; ++series) {
        const auto series_seed = neuro::pearl::derive_row_seed(root_seed, series);
        request.seed.assign(series_seed.begin(), series_seed.end());
        std::array<Sample, 64> samples;
        std::vector<int> mutation_history;
        for (std::uint32_t index = 0; index < 64; ++index) {
            request.attempt_index = index;
            auto& sample = samples[index];
            sample.series = series;
            sample.index = index;
            sample.kind = index ? "steady" : (series ? "rollover" : "cold");
            const auto resets_before = zero_cv_resets;
            active = &sample.io;
            const auto begin = Clock::now();
            PreparedInput prepared;
            try {
                prepared = neuro::pearl::prepare_zero_b(request);
            } catch (...) {
                active = nullptr;
                throw;
            }
            sample.total_ns = ns(begin);
            active = nullptr;
            const bool expect_reset = candidate && index == 0 && series != 0;
            require(zero_cv_resets == resets_before + (expect_reset ? 1 : 0) && zero_cv_failures == 0,
                    "zero-CV reset was not confined to a successful rollover");
            require(prepared.signal_attempt == index && prepared.mutation_rows.size() == index + 1 &&
                        prepared.changed_row == prepared.mutation_rows.back(),
                    "wrong attempt or mutation history");
            require(prepared.signal_a.size() == neuro::fullk::inner && prepared.signal_bt.empty() &&
                        prepared.noisy.a.empty() && prepared.noisy.bt.empty(),
                    "narrow sequential input returned a full matrix");
            if (index == 0) {
                require(prepared.signal_stamp != previous_stamp, "series replay retained the old signal stamp");
                previous_stamp = prepared.signal_stamp;
            } else {
                require(prepared.signal_stamp == previous_stamp, "steady attempt changed the signal stamp");
            }
            if (!bt_stamp) {
                bt_stamp = prepared.noisy.bt_resident_stamp;
                commitment_b = prepared.commitment_b;
            }
            require(bt_stamp == prepared.noisy.bt_resident_stamp && commitment_b == prepared.commitment_b,
                    "zero-B cache changed within one job");
            sample.result = fingerprint(prepared);
            sample.cache_a = cached_signal(prepared);
            if (index == 0) sample.cache_b = cached_bt(prepared);
            if (index == 0 || index == 63) verify_cache(request, prepared);
            if (index == 63) {
                mutation_history = prepared.mutation_rows;
                const auto duplicate = neuro::pearl::prepare_zero_b(request);
                require(duplicate.signal_stamp == prepared.signal_stamp && duplicate.signal_a.empty() &&
                            duplicate.signal_attempt == prepared.signal_attempt &&
                            duplicate.commitment_a == prepared.commitment_a &&
                            duplicate.a_noise_seed == prepared.a_noise_seed &&
                            duplicate.mutation_rows == prepared.mutation_rows &&
                            cached_signal(duplicate) == sample.cache_a,
                        "duplicate attempt changed cache or uploaded a repeated row");
            }
        }
        require(mutation_history.size() == 64, "missing final mutation history");
        const std::set<int> unique(mutation_history.begin(), mutation_history.end());
        const auto duplicates = static_cast<std::uint32_t>(64 - unique.size());
        duplicate_total += duplicates;
        for (auto& sample : samples) {
            sample.duplicates = duplicates;
            write_csv(csv, root.filename().string(), candidate ? "zerocv" : "baseline", sample);
        }
    }
    csv.close();
    require(csv.good(), "incomplete sample output");
    require(duplicate_total != 0, "fixture did not exercise repeated mutation rows");
    require(zero_cv_resets == (candidate ? series_count - 1 : 0) && zero_cv_failures == 0,
            "unexpected zero-CV reset count");
    std::ofstream verification(root / "verification.json");
    verification.exceptions(std::ios::badbit | std::ios::failbit);
    verification << "{\"schema\":\"neuro.prepseries11.verification.v1\",\"passed\":true,\"mode\":\""
                 << (candidate ? "zerocv" : "baseline") << "\",\"checks\":" << checks
                 << ",\"series\":" << series_count << ",\"attempts\":" << series_count * 64
                 << ",\"duplicate_rows\":" << duplicate_total
                 << ",\"zero_cv_resets\":" << zero_cv_resets << "}\n";
    verification.close();
}
} // namespace

extern "C" int __real_pearl_fill_random_a_row(const uint8_t*, int, int, int, int8_t*, int*);
extern "C" int __real_pearl_matrix_hash_digest(PearlMatrixHash*, const int8_t*, size_t, const uint8_t*,
                                               const uint64_t*, size_t, uint8_t*, size_t*);
extern "C" int __real_pearl_matrix_hash_from_cvs(PearlMatrixHash*, const int8_t*, size_t, const uint8_t*,
                                                 const uint8_t*, uint8_t*);
extern "C" void __real_blake3_hash_many(const uint8_t* const*, size_t, size_t, const uint32_t*, uint64_t,
                                        bool, uint8_t, uint8_t, uint8_t, uint8_t*);
extern "C" void __real_pearl_job_key(const uint8_t*, int, uint8_t*);
extern "C" void __real_pearl_derive_noise_seeds(const uint8_t*, const uint8_t*, const uint8_t*, uint32_t,
                                                uint32_t, int, uint8_t*, uint8_t*);
extern "C" void __real_pearl_keyed_digest_int8(const int8_t*, size_t, const uint8_t*, uint8_t*);
extern "C" void __real_pearl_build_perm_pairs_b(const uint8_t*, int, int, uint32_t*);
extern "C" void __real_pearl_fuse_noise_row_b_buf(int, int, int, const uint8_t*, const uint32_t*,
                                                  const int8_t*, int8_t*, int8_t*, int8_t*);

namespace {
void initialize_zero_cvs(const uint8_t* key, std::size_t size) {
    constexpr std::size_t chunk = 1024;
    constexpr std::uint8_t keyed = 1u << 4;
    constexpr std::uint8_t start = 1u << 0;
    constexpr std::uint8_t end = 1u << 1;
    zero_cv_ready = false;
    std::copy(key, key + 32, zero_cv_key.begin());
    const std::size_t chunks = size / chunk;
    const std::vector<std::uint8_t> zeros(size, 0);
    zero_cvs.resize(chunks * 32);
    std::uint32_t words[8];
    for (int i = 0; i < 8; ++i) {
        const std::size_t offset = static_cast<std::size_t>(i) * 4;
        words[i] = static_cast<std::uint32_t>(key[offset]) |
                   (static_cast<std::uint32_t>(key[offset + 1]) << 8) |
                   (static_cast<std::uint32_t>(key[offset + 2]) << 16) |
                   (static_cast<std::uint32_t>(key[offset + 3]) << 24);
    }
    for (std::size_t begin = 0; begin < chunks;) {
        const std::size_t count = std::min<std::size_t>(128, chunks - begin);
        const uint8_t* inputs[128];
        for (std::size_t i = 0; i < count; ++i) inputs[i] = zeros.data() + (begin + i) * chunk;
        __real_blake3_hash_many(inputs, count, chunk / 64, words, begin, true, keyed, start, end,
                                zero_cvs.data() + begin * 32);
        begin += count;
    }
    zero_cv_ready = true;
}
} // namespace

extern "C" int __wrap_pearl_fill_random_a_row(const uint8_t* seed, int seed_len, int m, int k,
                                               int8_t* a, int* row) {
    if (!active) return __real_pearl_fill_random_a_row(seed, seed_len, m, k, a, row);
    return observe(active->row_calls, active->row_ns,
                   [&] { return __real_pearl_fill_random_a_row(seed, seed_len, m, k, a, row); });
}
extern "C" int __wrap_pearl_matrix_hash_digest(PearlMatrixHash* hash, const int8_t* mat, size_t size,
                                                const uint8_t* key, const uint64_t* dirty, size_t count,
                                                uint8_t* out, size_t* rehashed) {
    if (!active) return __real_pearl_matrix_hash_digest(hash, mat, size, key, dirty, count, out, rehashed);
    size_t actual = 0;
    active->dirty += count;
    const bool reset = zero_cv_enabled && zero_cv_ready && size == 1536 * 4096 && count == 260 &&
                       std::equal(zero_cv_key.begin(), zero_cv_key.end(), key);
    if (reset) {
        const auto total_begin = Clock::now();
        ++active->digest_calls;
        ++zero_cv_resets;
        Digest zero_root{};
        const auto reset_begin = Clock::now();
        ++active->from_cvs_calls;
        const int reset_result = __real_pearl_matrix_hash_from_cvs(
            hash, mat, size, key, zero_cvs.data(), zero_root.data());
        active->from_cvs_ns += ns(reset_begin);
        if (reset_result != 0) {
            ++zero_cv_failures;
            active->digest_ns += ns(total_begin);
            return reset_result;
        }
        // replay_signal appends the four chunks of the new row after the old reset offsets.
        const int result = __real_pearl_matrix_hash_digest(
            hash, mat, size, key, dirty + count - 4, 4, out, &actual);
        active->digest_ns += ns(total_begin);
        active->rehashed += actual;
        if (rehashed) *rehashed = actual;
        return result;
    }
    const int result = observe(active->digest_calls, active->digest_ns, [&] {
        return __real_pearl_matrix_hash_digest(hash, mat, size, key, dirty, count, out, &actual);
    });
    active->rehashed += actual;
    if (rehashed) *rehashed = actual;
    return result;
}
extern "C" int __wrap_pearl_matrix_hash_from_cvs(PearlMatrixHash* hash, const int8_t* mat, size_t size,
                                                  const uint8_t* key, const uint8_t* cvs, uint8_t* out) {
    if (!active) return __real_pearl_matrix_hash_from_cvs(hash, mat, size, key, cvs, out);
    return observe(active->from_cvs_calls, active->from_cvs_ns, [&] {
        const int result = __real_pearl_matrix_hash_from_cvs(hash, mat, size, key, cvs, out);
        if (zero_cv_enabled && !zero_cv_ready && result == 0 && size == 1536 * 4096)
            initialize_zero_cvs(key, size);
        return result;
    });
}
extern "C" void __wrap_blake3_hash_many(const uint8_t* const* inputs, size_t count, size_t blocks,
                                         const uint32_t* key, uint64_t counter, bool increment,
                                         uint8_t flags, uint8_t start, uint8_t end, uint8_t* out) {
    if (!active) {
        __real_blake3_hash_many(inputs, count, blocks, key, counter, increment, flags, start, end, out);
        return;
    }
    active->hash_many_inputs += count;
    observe(active->hash_many_calls, active->hash_many_ns, [&] {
        __real_blake3_hash_many(inputs, count, blocks, key, counter, increment, flags, start, end, out);
    });
}
extern "C" void __wrap_pearl_job_key(const uint8_t* header, int size, uint8_t* out) {
    if (!active) return __real_pearl_job_key(header, size, out);
    observe(active->job_key_calls, active->job_key_ns, [&] { __real_pearl_job_key(header, size, out); });
}
extern "C" void __wrap_pearl_derive_noise_seeds(const uint8_t* job, const uint8_t* a, const uint8_t* b,
                                                 uint32_t m, uint32_t n, int salted, uint8_t* bseed,
                                                 uint8_t* aseed) {
    if (!active) return __real_pearl_derive_noise_seeds(job, a, b, m, n, salted, bseed, aseed);
    observe(active->derive_calls, active->derive_ns,
            [&] { __real_pearl_derive_noise_seeds(job, a, b, m, n, salted, bseed, aseed); });
}
extern "C" void __wrap_pearl_keyed_digest_int8(const int8_t* mat, size_t size, const uint8_t* key,
                                                uint8_t* out) {
    if (!active) return __real_pearl_keyed_digest_int8(mat, size, key, out);
    observe(active->keyed_calls, active->keyed_ns,
            [&] { __real_pearl_keyed_digest_int8(mat, size, key, out); });
}
extern "C" void __wrap_pearl_build_perm_pairs_b(const uint8_t* seed, int k, int rank, uint32_t* pairs) {
    if (!active) return __real_pearl_build_perm_pairs_b(seed, k, rank, pairs);
    observe(active->b_pairs_calls, active->b_pairs_ns,
            [&] { __real_pearl_build_perm_pairs_b(seed, k, rank, pairs); });
}
extern "C" void __wrap_pearl_fuse_noise_row_b_buf(int col, int k, int rank, const uint8_t* seed,
                                                   const uint32_t* pairs, const int8_t* signal,
                                                   int8_t* noisy, int8_t* el, int8_t* nr) {
    if (!active) return __real_pearl_fuse_noise_row_b_buf(col, k, rank, seed, pairs, signal, noisy, el, nr);
    observe(active->b_fuse_calls, active->b_fuse_ns, [&] {
        __real_pearl_fuse_noise_row_b_buf(col, k, rank, seed, pairs, signal, noisy, el, nr);
    });
}

int main(int argc, char** argv) {
    try {
        require(argc >= 3 && argc <= 4, "usage: prepseries11_probe baseline|zerocv DIR [series=8]");
        const std::string mode = argv[1];
        require(mode == "baseline" || mode == "zerocv", "unknown mode");
        const std::string count = argc == 4 ? argv[3] : "8";
        require(!count.empty() && count.size() <= 2 && count.find_first_not_of("0123456789") == std::string::npos,
                "invalid series count");
        const auto series = std::stoul(count);
        require(series >= 2 && series <= 64, "a rollover comparison requires 2 to 64 series");
        run(argv[2], static_cast<std::uint32_t>(series), mode == "zerocv");
        std::cout << "PASS checks " << checks << '\n';
        return 0;
    } catch (const std::exception& error) {
        std::cerr << "FAIL " << error.what() << '\n';
        return 1;
    }
}
