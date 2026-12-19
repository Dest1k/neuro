// SPDX-License-Identifier: MIT
// Identical workload for separate stock and snapshot processes. No mining or CUDA.
#include "neuro/pearl_input.hpp"
#include "cp_noise.h"
#include "blake3.h"
#include <algorithm>
#include <cassert>
#include <chrono>
#include <cstdio>
#include <cstring>
#include <string>
#include <vector>

using namespace neuro::pearl;
using Clock = std::chrono::steady_clock;
static unsigned builds, imports;
static int fault;

extern "C" {
int __real_neuro_zero_copy54(const uint8_t*, uint8_t*, size_t, uint8_t*);
int __wrap_neuro_zero_copy54(const uint8_t* key, uint8_t* tree, size_t bytes, uint8_t* out) {
    ++builds;
    if (fault == 1) return -1;
    return __real_neuro_zero_copy54(key, tree, bytes, out);
}
int __real_pearl_matrix_hash_from_tree(PearlMatrixHash*, const int8_t*, size_t, const uint8_t*,
                                       const uint8_t*, uint8_t*);
int __wrap_pearl_matrix_hash_from_tree(PearlMatrixHash* h, const int8_t* data, size_t n,
                                       const uint8_t* key, const uint8_t* tree, uint8_t* out) {
    ++imports;
    if (fault == 2) {
        pearl_matrix_hash_invalidate(h);
        return -1;
    }
    const int rc = __real_pearl_matrix_hash_from_tree(h, data, n, key, tree, out);
    if (!rc && fault == 3) out[0] ^= 1;
    return rc;
}
}

static void record(blake3_hasher& transcript, const PreparedInput& x) {
    auto add = [&](const auto& a) {
        blake3_hasher_update(&transcript, a.data(), a.size() * sizeof(a[0]));
    };
    add(x.job_key);
    add(x.commitment_a);
    add(x.commitment_b);
    add(x.a_noise_seed);
    add(x.b_noise_seed);
    add(x.row_seed);
    add(x.signal_a);
    add(x.mutation_rows);
}

static void verify(const Request& r, const PreparedInput& x) {
    std::vector<int8_t> expected(1536 * 4096), actual;
    for (unsigned i = 0; i <= r.attempt_index; ++i) {
        const auto seed = derive_row_seed(r.seed, i);
        int row = -1;
        assert(pearl_fill_random_a_row(seed.data(), seed.size(), 1536, 4096,
                                       expected.data(), &row) == 0);
        assert(x.mutation_rows.at(i) == row);
    }
    copy_cached_signal(x.signal_stamp, x.signal_attempt, actual);
    assert(actual == expected);
    Digest root{};
    pearl_keyed_digest_int8(expected.data(), expected.size(), x.job_key.data(), root.data());
    assert(root == x.commitment_a);
}

int main(int argc, char** argv) {
    assert(argc == 2);
    const bool checks = std::string(argv[1]) == "check";
    const unsigned count = checks ? 11 : 129;
    Request r;
    r.shape = {1536, 5120};
    r.defer_a_noise = r.narrow_deferred = true;
    r.header.assign(header_bytes, 42);
    r.seed.assign(attempt_seed_bytes, 0);
    blake3_hasher transcript;
    blake3_hasher_init(&transcript);
    unsigned long long cold = 0, first = 0, reuse = 0, steady = 0;
    std::uint64_t last_stamp = 0;
    for (unsigned s = 0; s < count; ++s) {
        r.seed[0] = static_cast<uint8_t>(s);
        // A -> B -> A. On B, fail export, then invalidate at import and
        // reject an inconsistent return. Recovery must rebuild from real rows.
        if (checks) {
            r.header[0] = s >= 3 && s < 9 ? 77 : 42;
            fault = s >= 4 && s <= 6 ? int(s - 3) : 0;
        }
        for (unsigned i = 0; i < max_attempts; ++i) {
            r.attempt_index = i;
            const auto start = Clock::now();
            auto x = prepare_zero_b(r);
            const auto elapsed = std::chrono::duration_cast<std::chrono::nanoseconds>(
                Clock::now() - start).count();
            (i ? steady : !s ? cold : s == 1 ? first : reuse) += elapsed;
            assert(x.signal_stamp && (i ? x.signal_stamp == last_stamp : x.signal_stamp != last_stamp));
            last_stamp = x.signal_stamp;
            assert(x.signal_a.size() == 4096 && x.signal_attempt == i &&
                   x.mutation_rows.size() == i + 1 && x.changed_row == x.mutation_rows.back());
            record(transcript, x);
            if (checks && (i == 0 || i == 1 || i == 63)) verify(r, x);
        }
    }
    Digest digest{};
    blake3_hasher_finalize(&transcript, digest.data(), digest.size());
    std::printf("%llu,%llu,%llu,%llu,%u,%u,", cold, first, reuse, steady, builds, imports);
    for (auto byte : digest) std::printf("%02x", unsigned(byte));
    std::puts("");
}
