// SPDX-License-Identifier: MIT
// Count actual donor calls without substituting the bytes they produce.
#include "neuro/pearl_input.hpp"
#include <cp_noise.h>
#include <algorithm>
#include <array>
#include <atomic>
#include <cstdlib>
#include <iostream>
#include <set>
#include <string>
#include <stdexcept>
#include <thread>
#include <vector>

namespace {
namespace pearl = neuro::pearl;
using Id = std::thread::id;
const Id owner = std::this_thread::get_id();
unsigned cores;
bool rows;
std::array<std::atomic<int>, 6016> visits{};
std::array<Id, 6016> writers{};
std::atomic<int> done{0}, active{0};

void require(bool ok, const char* message) {
    if (!ok) throw std::runtime_error(message);
}

void reset() {
    rows = false;
    done = 0;
    for (auto& count : visits) count = 0;
}

void check_prefix(int count, unsigned threads) {
    require(std::this_thread::get_id() == owner && !active && done == count, "unfinished block");
    std::set<Id> ids;
    for (int i = 0; i < count; ++i) {
        require(visits[i] == 1, "row omitted or repeated");
        ids.insert(writers[i]);
    }
    if (count) require(ids.count(owner) && ids.size() == threads, "wrong row owners");
}

void exercise(int cols) {
    pearl::Request r;
    r.shape = {1536, cols};
    r.header.assign(pearl::header_bytes, 0x3a);
    r.seed.assign(pearl::attempt_seed_bytes, 0x1f);
    r.defer_a_noise = true;
    reset();
    // Materialized Bt always uses the sequential donor path.
    auto reference = pearl::prepare_zero_b(r);
    check_prefix(cols, 1);
    r.narrow_deferred = true;
    auto other = r;
    other.header[0] ^= 0x42;
    const auto threads = std::clamp(cores, 1u, 4u);
    struct Interrupted {};
    for (int boundary : {512, ((cols - 1) / 512) * 512}) {
        reset();
        auto old = pearl::prepare_zero_b(other);
        check_prefix(cols, threads);
        int prefix = 0;
        bool interrupt = true;
        const auto poll = [&] {
            require(std::this_thread::get_id() == owner, "control from worker");
            if (!rows) return;
            check_prefix(prefix, threads);
            if (interrupt && prefix == boundary) throw Interrupted{};
            prefix += 512;
        };
        reset();
        try {
            (void)pearl::prepare_zero_b(r, poll);
            throw std::runtime_error("missed cancellation");
        } catch (const Interrupted&) {}
        check_prefix(boundary, threads);
        std::vector<std::int8_t> bytes;
        try {
            pearl::copy_cached_noisy_bt(old.noisy.bt_resident_stamp, bytes);
            throw std::runtime_error("partial replacement visible");
        } catch (const std::invalid_argument&) {}
        prefix = 0;
        interrupt = false;
        reset();
        const auto retry = pearl::prepare_zero_b(r, poll);
        check_prefix(cols, threads);
        require(prefix == ((cols + 511) / 512) * 512, "poll count");
        pearl::copy_cached_noisy_bt(retry.noisy.bt_resident_stamp, bytes);
        require(bytes == reference.noisy.bt && retry.b_noise_seed == reference.b_noise_seed &&
                retry.commitment_b == reference.commitment_b, "Bt differs after retry");
        reset();
        const auto hit = pearl::prepare_zero_b(r, poll);
        require(!rows && !done && hit.noisy.bt_resident_stamp == retry.noisy.bt_resident_stamp,
                "cache hit rebuilt Bt");
        std::cout << cols << " rows, " << threads << " CPU thread(s), cancelled at "
                  << boundary << ", retry identical\n";
    }
}
} // namespace

extern "C" unsigned __wrap__ZNSt6thread20hardware_concurrencyEv() { return cores; }
extern "C" decltype(pearl_build_perm_pairs_b) __real_pearl_build_perm_pairs_b;
extern "C" void __wrap_pearl_build_perm_pairs_b(const uint8_t* seed, int k, int rank, uint32_t* pairs) {
    __real_pearl_build_perm_pairs_b(seed, k, rank, pairs);
    rows = true;
}
extern "C" decltype(pearl_fuse_noise_row_b_buf) __real_pearl_fuse_noise_row_b_buf;
extern "C" void __wrap_pearl_fuse_noise_row_b_buf(int col, int k, int rank, const uint8_t* seed,
        const uint32_t* pairs, const int8_t* signal, int8_t* out, int8_t* el, int8_t* nr) {
    ++active;
    if (col < 0 || col >= int(visits.size()) || visits[col]++ != 0) std::abort();
    writers[col] = std::this_thread::get_id();
    __real_pearl_fuse_noise_row_b_buf(col, k, rank, seed, pairs, signal, out, el, nr);
    ++done;
    --active;
}

int main(int argc, char** argv) {
    require(argc == 2, "expected logical CPU count");
    cores = std::stoul(argv[1]);
    exercise(5120);
#ifdef NEURO_GB202GEO1
    exercise(6016);
#endif
}
