// CPU only. Record the real donor's scratch row after fusion.
// Leave the production adapter, destination and donor arguments unchanged.
#include "neuro/pearl_input.hpp"
#include "cp_noise.h"
#include <algorithm>
#include <array>
#include <cstdint>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <vector>

using namespace neuro::pearl;
using Bytes = std::vector<int8_t>;
constexpr int M = 1536, N = 5120, K = 4096, R = 128;
static_assert(K == neuro::fullk::inner && R == neuro::fullk::rank);

struct Compressed {
    Bytes u = Bytes(N * R);
    std::array<uint8_t, 2 * K> pairs{};
};
Compressed b;
int rows = 0;
bool track = true;
void check(bool good, const char* text) {
    if (!good) throw std::runtime_error(text);
}

extern "C" void __real_pearl_fuse_noise_row_b_buf(
    int, int, int, const uint8_t*, const uint32_t*, const int8_t*, int8_t*, int8_t*, int8_t*);
extern "C" void __wrap_pearl_fuse_noise_row_b_buf(
    int col, int k, int rank, const uint8_t* seed, const uint32_t* pairs, const int8_t* signal,
    int8_t* dense, int8_t* uniform, int8_t* noise) {
    if (track) {
        check(k == K && rank == R && col == rows && col < N && signal == nullptr, "wrong panel");
        if (!col) {
            for (int j = 0; j < K*2; ++j) {
                check(pairs[j] < R, "pair outside rank before narrowing");
                b.pairs[j] = static_cast<uint8_t>(pairs[j]);
            }
        }
    }
    __real_pearl_fuse_noise_row_b_buf(col, k, rank, seed, pairs, signal, dense, uniform, noise);
    if (!track) return;
    for (int j = 0; j < R; ++j) {
        check(uniform[j] >= -16 && uniform[j] <= 47, "unexpected uniform range");
        b.u[col*R+j] = uniform[j];
    }
    ++rows;
}

void compare(const char* label, uint64_t stamp, const Bytes& ref, bool fresh) {
    check(stamp && ref.size() == N*K && rows == (fresh ? N : 0), "invalid reference or cache action");
    size_t naive_diff = 0;
    for (int col = 0; col < N; ++col) {
        const auto* u = b.u.data() + col*R;
        const auto* row = ref.data() + col*K;
        for (int k = 0; k < K; k += 4) {
            uint32_t plus = 0, minus = 0, expected = 0;
            for (int j = 0; j < 4; ++j) {
                int p = u[b.pairs[2*(k+j)]], m = u[b.pairs[2*(k+j)+1]];
                check(p - m == int(row[k+j]), "signed mismatch");
                plus |= uint32_t(p + 16) << (8*j);
                minus |= uint32_t(m + 16) << (8*j);
                expected |= uint32_t(uint8_t(row[k+j])) << (8*j);
            }
            uint32_t packed = ((plus + 0x80808080u) - minus) ^ 0x80808080u;
            check(packed == expected, "packed mismatch");
            naive_diff += (plus - minus != expected);
        }
    }
    check(naive_diff > 0, "negative control unexpectedly passed");
    std::cout << label << " stamp=" << stamp << " donor_rows=" << rows << " bytes=" << ref.size()
              << " signed_errors=0 packed_errors=0 naive_word_errors=" << naive_diff << '\n';
}

struct Case {
    uint64_t stamp;
    Bytes dense;
    Compressed compressed;
};
Case sample(const char* label, const Request& req, bool fresh) {
    rows = 0;
    auto p = prepare_zero_b(req);
    const auto stamp = p.noisy.bt_resident_stamp;
    check(p.noisy.bt.empty() == req.narrow_deferred, "wrong dense exposure");
    Bytes reload;
    copy_cached_noisy_bt(stamp, reload);
    if (!req.narrow_deferred) check(p.noisy.bt == reload, "dense reload mismatch");
    compare(label, stamp, reload, fresh);
    return {stamp, std::move(reload), b};
}

void stale(uint64_t stamp) {
    Bytes out;
    try { copy_cached_noisy_bt(stamp, out); }
    catch (const std::invalid_argument&) { return; }
    throw std::runtime_error("stale stamp accepted");
}
void equal(const Case& first, const Case& second, bool fresh) {
    check((first.stamp != second.stamp) == fresh && first.dense == second.dense &&
          first.compressed.u == second.compressed.u &&
          first.compressed.pairs == second.compressed.pairs, "reload identity mismatch");
}
void write_pair(const std::string& base, const Case& x) {
    std::ofstream out;
    out.exceptions(std::ios::badbit | std::ios::failbit);
    out.open(base+".bin", std::ios::binary);
    out.write(reinterpret_cast<const char*>(x.compressed.u.data()), x.compressed.u.size());
    out.write(reinterpret_cast<const char*>(x.compressed.pairs.data()), x.compressed.pairs.size());
    out.close();
    out.open(base+".raw", std::ios::binary);
    out.write(reinterpret_cast<const char*>(x.dense.data()), x.dense.size());
    out.close();
}

int main() try {
    Request job;
    job.shape = {M, N};
    job.defer_a_noise = true;
    job.cert_version = 3;
    for (int i = 0; i < header_bytes; ++i) job.header.push_back(uint8_t(11 + 7*i));
    for (int i = 0; i < attempt_seed_bytes; ++i) job.seed.push_back(uint8_t(13*i*i + 17*i + 29));
    const auto h0 = sample("first-v3", job, true);
    job.narrow_deferred = true;
    ++job.attempt_index;
    equal(h0, sample("next-A", job, false), false);
    job.header[0] ^= 0x80;
    job.attempt_index = 0;
    const auto h1 = sample("new-header-v3", job, true);
    check(h0.stamp != h1.stamp && h0.dense != h1.dense && h0.compressed.pairs != h1.compressed.pairs
          && h0.compressed.u != h1.compressed.u, "header change ignored");
    stale(h0.stamp);
    // Change the resident B shape while keeping the same header and v3.
    auto evict = job;
    evict.shape = {1024, 1024};
    track = false;
    const auto temp = prepare_zero_b(evict).noisy.bt_resident_stamp;
    track = true;
    check(temp && temp != h1.stamp, "eviction failed");
    stale(h1.stamp);
    job.narrow_deferred = false;
    equal(h1, sample("restamp-same-header-v3", job, true), true);
    stale(temp);
    job.header[0] ^= 0x80;
    const auto returned = sample("return-v3", job, true);
    equal(h0, returned, true);
    job.narrow_deferred = true;
    equal(returned, sample("cached-reload-v3", job, false), false);
    write_pair("compact-bt", h0);
    write_pair("compact-bt-next", h1);
    std::cout << "PASS compact-v3 cases=6 byte_comparisons_per_decoder=" << size_t(6)*N*K << '\n';
} catch (const std::exception& e) {
    std::cerr << "FAIL " << e.what() << '\n';
    return 1;
}
