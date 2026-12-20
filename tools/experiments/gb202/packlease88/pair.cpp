// SPDX-License-Identifier: MIT
// Device misses only. Exercise the real CPU upload preparation and input cache.
#include "neuro/pearl_input.hpp"
#include "compact_layout.cuh"
#include <chrono>
#include <cstring>
#include <iostream>
#include <memory>
#include <mutex>
#include <new>
#include <stdexcept>
#include <utility>

namespace neuro {
#define NEURO_PACKCACHE85 1
namespace base {
#define NEURO_PACKLEASE88 0
#include "base.inc"
#undef NEURO_PACKLEASE88
}
namespace cached {
#define NEURO_PACKLEASE88 1
#include "lease.inc"
#undef NEURO_PACKLEASE88
}
#undef NEURO_PACKCACHE85

#include "oracle.inc"

bool matches(const std::shared_ptr<const cached::PackedBtOwner>& owner, const Bytes& expected) {
    return owner && owner->size() == expected.size() &&
           std::memcmp(owner->data(), expected.data(), expected.size()) == 0;
}

#ifdef TEST_ALLOC_FAILURE
// Link wrappers only in the untimed binary. The snapshot takes a reader lease
// first. Arm the scalar failure only after the actual packed array allocation.
enum class Fault { none, array, owner, armed, injected };
thread_local Fault fault = Fault::none;
extern "C" void* __real__Znam(std::size_t);
extern "C" void* __real__Znwm(std::size_t);

extern "C" void* __wrap__Znam(std::size_t n) {
    if (n == count && fault == Fault::array) {
        fault = Fault::injected;
        throw std::bad_alloc();
    }
    void* data = __real__Znam(n);
    if (n == count && fault == Fault::owner) fault = Fault::armed;
    return data;
}

extern "C" void* __wrap__Znwm(std::size_t n) {
    if (fault == Fault::armed) {
        fault = Fault::injected;
        throw std::bad_alloc();
    }
    return __real__Znwm(n);
}

// A matching generation alone cannot authenticate a cached representation.
void check_metadata() {
    const auto input = prepare(4);
    const auto expected = reference(source(input));
    auto& state = cached::cache();
    cached::Uploads prior;
    cached::prepare_bt_upload(prior, input, true, count);
    for (int i = 0; i < 3; ++i) {
        if (i == 0) ++state.packed_bt_shape.rows;
        if (i == 1) ++state.packed_bt_shape.cols;
        if (i == 2) {
            state.packed_bt = std::make_shared<const cached::PackedBtOwner>(
                std::make_unique<std::int8_t[]>(16), 16);
        }
        const auto invalid = state.packed_bt;
        cached::Uploads replacement;
        cached::prepare_bt_upload(replacement, input, true, count);
        check(invalid != state.packed_bt && replacement.bt_packed == state.packed_bt);
        check(matches(replacement.bt_packed, expected) && matches(prior.bt_packed, expected));
        check(state.packed_bt_shape.rows == input.shape.rows &&
              state.packed_bt_shape.cols == input.shape.cols);
    }
}

void exercise(Fault fail) {
    auto first = prepare(1);
    const auto expected = reference(source(first));
    cached::Uploads old;
    const auto* p = cached::prepare_bt_upload(old, first, true, count);
    check(matches(old.bt_packed, expected) && old.bt_packed->data() == p);
    std::weak_ptr<const cached::PackedBtOwner> lease = old.bt_packed;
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
    reject(first, count);
    auto& state = cached::cache();
    check(state.packed_bt == old.bt_packed);
    const auto next = reference(source(second));
    if (fail != Fault::none) {
        cached::Uploads failed;
        fault = fail;
        try {
            cached::prepare_bt_upload(failed, second, true, count);
            throw std::runtime_error("expected allocation failure");
        } catch (const std::bad_alloc&) {
            check(fault == Fault::injected);
            fault = Fault::none;
        }
        check(!state.packed_bt && !state.packed_bt_stamp && !failed.bt_packed);
        check(lease.use_count() == 1 && matches(old.bt_packed, expected));
    }
    cached::Uploads current;
    const auto* q = cached::prepare_bt_upload(current, second, true, count);
    check(matches(current.bt_packed, next) && q == current.bt_packed->data());
    check(p != q && expected != next && matches(old.bt_packed, expected));
    check(state.packed_bt == current.bt_packed && state.packed_bt_stamp == second.bt_resident_stamp);
    reject(first, count);
    check(lease.use_count() == 1);
    old.bt_packed.reset();
    check(lease.expired() && matches(current.bt_packed, next));
}

void run() {
    check_metadata();
    for (auto fail : {Fault::none, Fault::array, Fault::owner}) exercise(fail);
    std::cerr << "PASS metadata, replacement, stale input, fallbacks and two allocation failures\n";
}
#else
template<class U, class State, class Prepare>
auto timed(State& state, Prepare upload, const Input& input, const Bytes& expected, bool hit) {
    U u;
    const auto* prior = state.packed_bt.get();
    const auto start = Clock::now();
    const auto* p = upload(u, input, true, count);
    const auto end = Clock::now();
    check(u.bt_packed && u.bt_packed == state.packed_bt && u.bt_packed->size() == count);
    check(u.bt_packed->data() == p && (hit ? prior == u.bt_packed.get() : !prior));
    check(p && std::memcmp(p, expected.data(), count) == 0);
    return std::chrono::duration_cast<std::chrono::nanoseconds>(end - start).count();
}

template<class State>
void clear(State& state) {
    state.packed_bt.reset();
    state.packed_bt_stamp = 0;
    state.packed_bt_shape = {};
}

void compare(bool hit, const Input& input, const Bytes& expected) {
    const auto a = [&] {
        return timed<base::Uploads>(base::cache(), base::prepare_bt_upload, input, expected, hit);
    };
    const auto b = [&] {
        return timed<cached::Uploads>(cached::cache(), cached::prepare_bt_upload, input, expected, hit);
    };
    for (int i = -4; i < 32; ++i) {
        if (!hit) {
            clear(base::cache());
            clear(cached::cache());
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
    const auto input = prepare(3);
    const auto expected = reference(source(input));
    std::cout << "packed_cache,pair,order,control_ns,packlease88_ns\n";
    compare(false, input, expected);
    compare(true, input, expected);
}
#endif
} // namespace neuro

int main() { neuro::run(); }
