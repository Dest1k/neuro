// SPDX-License-Identifier: MIT
#include "neuro/pearl_input.hpp"

#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <new>
#include <stdexcept>
#include <vector>

namespace {
namespace pearl = neuro::pearl;

// Only this test executable replaces allocation. Limit the failure to the
// calling thread and the one pairs_b buffer in a narrow, deferred miss.
thread_local bool fail_pairs = false;
constexpr std::size_t pair_bytes = 2 * neuro::fullk::inner * sizeof(std::uint32_t);

void interrupted_replacement() {
    pearl::Request request;
    request.shape = {1024, 2048};
    request.header.assign(pearl::header_bytes, 0x33);
    request.seed.assign(pearl::attempt_seed_bytes, 0x5a);
    request.defer_a_noise = request.narrow_deferred = true;
    request.cert_version = 2;
    auto first = pearl::prepare_zero_b(request);
    auto stamp = first.noisy.bt_resident_stamp;
    std::vector<std::int8_t> saved, actual;
    pearl::copy_cached_noisy_bt(stamp, saved);

    // The same attempt hits both caches. A hit must skip the new Bt poll.
    int callbacks = 0;
    auto hit = pearl::prepare_zero_b(request, [&] { ++callbacks; });
    if (hit.noisy.bt_resident_stamp != stamp || callbacks != 2)
        throw std::runtime_error("unexpected work on a Bt hit");

    // Keep signal A hot. Changing the certificate binding forces a Bt miss.
    request.cert_version = 3;
    struct Interrupted {};
    const int before_pairs = callbacks + 1;
    callbacks = 0;
    fail_pairs = true;
    try {
        (void)pearl::prepare_zero_b(request, [&] {
            if (++callbacks == before_pairs) throw Interrupted{};
        });
        throw std::runtime_error("missing poll before Bt allocation");
    } catch (const Interrupted&) {}
    if (!fail_pairs) throw std::runtime_error("Bt scratch allocated before poll");
    fail_pairs = false;
    pearl::copy_cached_noisy_bt(stamp, actual);
    if (actual != saved) throw std::runtime_error("Bt changed before scratch allocation");

    // After the new poll there are row checks at columns 0, 512, 1024 and 1536.
    // Interrupt at the first new boundary (512) and the old boundary (1024).
    for (int stop : {before_pairs + 2, before_pairs + 3}) {
        request.cert_version = 3;
        callbacks = 0;
        try {
            (void)pearl::prepare_zero_b(request, [&] {
                if (++callbacks == stop) throw Interrupted{};
            });
            throw std::runtime_error("interruption during Bt replacement was not exercised");
        } catch (const Interrupted&) {}
        try {
            pearl::copy_cached_noisy_bt(stamp, actual);
            if (actual != saved) throw std::runtime_error("partial Bt published under old stamp");
        } catch (const std::invalid_argument&) {
            // Invalidating the old stamp is also safe.
        }
        request.cert_version = 2;
        auto replay = pearl::prepare_zero_b(request);
        pearl::copy_cached_noisy_bt(replay.noisy.bt_resident_stamp, actual);
        if (actual != saved) throw std::runtime_error("wrong Bt after interrupted replacement");
        pearl::fuse_noisy_a(replay);
        if (replay.noisy.bt != saved) throw std::runtime_error("wrong deferred Bt after retry");
        if (stamp == replay.noisy.bt_resident_stamp)
            throw std::runtime_error("Bt retry reused the interrupted stamp");
        stamp = replay.noisy.bt_resident_stamp;
    }
}

void interrupted_fill() {
    pearl::Request r;
    r.shape = {1024, 2048};
    r.header.assign(pearl::header_bytes, 0x33);
    r.seed.assign(pearl::attempt_seed_bytes, 0x5a);
    r.defer_a_noise = r.narrow_deferred = true;
    r.cert_version = 3;
    std::vector<std::int8_t> expected, saved, actual;
    const auto full = pearl::prepare_zero_b(r);
    pearl::copy_cached_noisy_bt(full.noisy.bt_resident_stamp, expected);

    // Two common checks, one before scratch, then 32 fills of 256 KiB and
    // four row polls at the 512-row step.
    // Interrupt at first touch, 1 MiB, the exact old size, and the final size.
    struct Interrupted {};
    for (int stop : {4, 7, 19, 35}) {
        r.shape.cols = 1024;
        const auto old = pearl::prepare_zero_b(r).noisy.bt_resident_stamp;
        pearl::copy_cached_noisy_bt(old, saved);
        r.shape.cols = 2048;
        int checks = 0;
        try {
            (void)pearl::prepare_zero_b(r, [&] {
                if (++checks == stop) throw Interrupted{};
            });
            throw std::runtime_error("missing control check during Bt fill");
        } catch (const Interrupted&) {}
        try {
            pearl::copy_cached_noisy_bt(old, actual);
            throw std::runtime_error("old Bt stamp survived an interrupted fill");
        } catch (const std::invalid_argument&) {}

        r.shape.cols = 1024;
        const auto retry = pearl::prepare_zero_b(r).noisy.bt_resident_stamp;
        pearl::copy_cached_noisy_bt(retry, actual);
        if (retry == old || actual != saved)
            throw std::runtime_error("wrong Bt after retry at original size");
        r.shape.cols = 2048;
        checks = 0;
        const auto resized = pearl::prepare_zero_b(r, [&] { ++checks; });
        pearl::copy_cached_noisy_bt(resized.noisy.bt_resident_stamp, actual);
        if (checks != 39)
            throw std::runtime_error("expected 39 control checks during Bt resize");
        if (actual != expected)
            throw std::runtime_error("controlled Bt resize differs from reference");
    }
}

void check_change(int from, int to) {
    pearl::Request request;
    request.shape = {128, from};
    request.header.assign(pearl::header_bytes, 0x33);
    request.seed.assign(pearl::attempt_seed_bytes, 0x5a);
    request.defer_a_noise = request.narrow_deferred = true;
    const auto first = pearl::prepare_zero_b(request);
    const auto stamp = first.noisy.bt_resident_stamp;
    std::vector<std::int8_t> saved, actual;
    pearl::copy_cached_noisy_bt(stamp, saved);

    request.shape.cols = to;
    fail_pairs = true;
    bool failed = false;
    try {
        (void)pearl::prepare_zero_b(request);
    } catch (const std::bad_alloc&) {
        failed = !fail_pairs;
    }
    fail_pairs = false;
    if (!failed) throw std::runtime_error("pairs_b allocation failure was not exercised");

    pearl::copy_cached_noisy_bt(stamp, actual);
    if (actual != saved) throw std::runtime_error("old Bt stamp returned changed bytes after failure");

    const auto second = pearl::prepare_zero_b(request);
    pearl::copy_cached_noisy_bt(second.noisy.bt_resident_stamp, actual);
    if (actual.size() != static_cast<std::size_t>(to) * neuro::fullk::inner)
        throw std::runtime_error("wrong Bt size after retry");
    try {
        pearl::copy_cached_noisy_bt(stamp, actual);
    } catch (const std::invalid_argument&) {
        return;
    }
    throw std::runtime_error("old Bt stamp accepted after successful replacement");
}
} // namespace

void* operator new(std::size_t bytes) {
    if (fail_pairs && bytes == pair_bytes) {
        fail_pairs = false;
        throw std::bad_alloc();
    }
    if (void* p = std::malloc(bytes ? bytes : 1)) return p;
    throw std::bad_alloc();
}

void operator delete(void* p) noexcept { std::free(p); }
void operator delete(void* p, std::size_t) noexcept { std::free(p); }

int main() {
    try {
        interrupted_replacement();
        interrupted_fill();
        check_change(128, 256);
        check_change(256, 128);
        return 0;
    } catch (const std::exception& e) {
        std::fprintf(stderr, "Bt cache check failed: %s\n", e.what());
        return 1;
    }
}
