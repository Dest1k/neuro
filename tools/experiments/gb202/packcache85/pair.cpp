// SPDX-License-Identifier: MIT
// Each prepare_bt_upload call models a device miss. No CUDA work is submitted.
#include "neuro/pearl_input.hpp"
#include "compact_layout.cuh"
#include <chrono>
#include <cstring>
#include <iostream>
#include <memory>
#include <mutex>
#include <stdexcept>
#include <type_traits>

namespace neuro {
namespace view {
#define NEURO_BTVIEW41 1
#define NEURO_PACKCACHE85 0
#include "upload.inc"
#undef NEURO_PACKCACHE85
#undef NEURO_BTVIEW41
}
namespace cached {
#define NEURO_PACKCACHE85 1
#include "upload.inc"
#undef NEURO_PACKCACHE85
}

using Bytes = std::vector<std::int8_t>;
using Input = fullk::Input;
using Clock = std::chrono::steady_clock;
constexpr std::size_t count = 5120 * fullk::inner;
static_assert(fullk::inner == 4096);

void check(bool ok) {
    if (!ok) throw std::runtime_error("PACKCACHE85 invariant failed");
}

Input prepare(int job) {
    pearl::Request r;
    r.shape = {1536, 5120};
    r.header.assign(pearl::header_bytes, 0x33);
    r.header[0] = static_cast<std::uint8_t>(job);
    r.seed.assign(pearl::attempt_seed_bytes, 0x5a);
    r.defer_a_noise = r.narrow_deferred = true;
    auto input = pearl::prepare_zero_b(r, [] {}).noisy;
    check(input.bt.empty() && input.bt_resident_stamp);
    return input;
}

Bytes source(const Input& input) {
    Bytes data;
    pearl::copy_cached_noisy_bt(input.bt_resident_stamp, data);
    check(data.size() == count);
    return data;
}

// Decode destination ordinals independently of the linked host packing code.
Bytes reference(const Bytes& data) {
    Bytes expected(data.size());
    for (std::size_t v = 0; v < data.size() / 16; ++v) {
        const auto slab = v / 512;
        const auto p = (slab / 64) * 128 + (v / 4) % 128;
        const auto row = (p / 64) * 64 + ((p / 2) % 4) * 16 + ((p / 8) % 8) * 2 + p % 2;
        const auto k = (slab % 64) * 64 + ((v % 4) ^ ((p / 2) % 4)) * 16;
        std::memcpy(expected.data() + v * 16, data.data() + row * fullk::inner + k, 16);
    }
    return expected;
}

void reject(const Input& input, std::size_t size) {
    cached::Uploads u;
    try {
        cached::prepare_bt_upload(u, input, true, size);
    } catch (const std::invalid_argument&) {
        check(!u.bt_packed);
        return;
    }
    throw std::runtime_error("unexpected acceptance");
}

void fallback(const Input& input, bool sparse, const Bytes& expected) {
    cached::Uploads u;
    const auto* out = cached::prepare_bt_upload(u, input, sparse, expected.size());
    check(!u.bt_packed && out && std::memcmp(out, expected.data(), expected.size()) == 0);
}

void exercise() {
    auto first = prepare(1);
    const auto expected = reference(source(first));
    cached::Uploads old;
    const auto* p = cached::prepare_bt_upload(old, first, true, count);
    check(old.bt_packed && old.bt_packed->data() == p && *old.bt_packed == expected);
    std::weak_ptr<const Bytes> lease = old.bt_packed;
    {
        cached::Uploads repeat;
        check(cached::prepare_bt_upload(repeat, first, true, count) == p);
        check(repeat.bt_packed == old.bt_packed);
    }
    reject(first, count - 16);
    auto zero = first;
    zero.bt_resident_stamp = 0;
    reject(zero, count);
    fallback(first, false, source(first));
    {
        auto full = first;
        full.bt = source(first);
        fallback(full, true, expected);
        full.bt_resident_stamp = 0;
        full.bt[0] ^= 1;
        fallback(full, true, reference(full.bt));
        full.shape.cols = 6016;
        full.bt.resize(6016 * fullk::inner, 45);
        fallback(full, true, reference(full.bt));
    }
    auto second = prepare(2);
    check(second.bt_resident_stamp != first.bt_resident_stamp);
    // Stale input matches the ready packed entry but fails the snapshot check.
    reject(first, count);
    check(cached::cache().packed_bt == old.bt_packed);
    cached::Uploads current;
    const auto second_bytes = reference(source(second));
    const auto* q = cached::prepare_bt_upload(current, second, true, count);
    check(current.bt_packed && q == current.bt_packed->data() && *current.bt_packed == second_bytes);
    check(p != q && expected != second_bytes && *old.bt_packed == expected);
    reject(first, count);
    // Model the end of the earlier transfer. Nothing in Cache should pin it.
    check(lease.use_count() == 1);
    old.bt_packed.reset();
    check(lease.expired() && *current.bt_packed == second_bytes);
}

template<class U, class Prepare>
auto timed(Prepare prepare_upload, const Input& input, const Bytes& expected, bool hit) {
    U u;
    const auto* prior = cached::cache().packed_bt.get();
    const auto start = Clock::now();
    const auto* p = prepare_upload(u, input, true, count);
    const auto end = Clock::now();
    check(p && std::memcmp(p, expected.data(), count) == 0);
    if constexpr (std::is_same_v<U, cached::Uploads>) {
        check(u.bt_packed && u.bt_packed == cached::cache().packed_bt);
        check(u.bt_packed->data() == p && (hit ? prior == u.bt_packed.get() : !prior));
    } else {
        check(u.bt_fallback.data() == p);
    }
    return std::chrono::duration_cast<std::chrono::nanoseconds>(end - start).count();
}

void compare(bool hit, const Input& input, const Bytes& expected) {
    auto& state = cached::cache();
    const auto a = [&] { return timed<view::Uploads>(view::prepare_bt_upload, input, expected, false); };
    const auto b = [&] { return timed<cached::Uploads>(cached::prepare_bt_upload, input, expected, hit); };
    for (int i = -4; i < 32; ++i) {
        if (!hit) {
            state.packed_bt.reset();
            state.packed_bt_stamp = 0;
            state.packed_bt_shape = {};
        }
        const int phase = (i + 4) % 4;
        const bool reversed = phase == 1 || phase == 2;
        const auto first = reversed ? b() : a();
        const auto second = reversed ? a() : b();
        if (i >= 0)
            std::cout << (hit ? "hit" : "cold") << ',' << i << ',' << (reversed ? "BA" : "AB")
                      << ',' << (reversed ? second : first) << ',' << (reversed ? first : second) << '\n';
    }
}

void run() {
    exercise();
    const auto input = prepare(3);
    const auto expected = reference(source(input));
    std::cout << "packed_cache,pair,order,btview41_ns,packcache85_ns\n";
    compare(false, input, expected);
    // The final cold sample populated the single retained CPU entry.
    compare(true, input, expected);
}
} // namespace neuro

int main() { neuro::run(); }
