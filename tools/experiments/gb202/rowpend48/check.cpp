// SPDX-License-Identifier: MIT
// The transfer completes in __wrap_cudaStreamSynchronize, never in the callback.
#include "pending.hpp"
#include "../pinindex44/fake_cuda.hpp"
#include "../rowuse47/common.hpp"
#include <atomic>
#include <chrono>
#include <thread>

namespace p = neuro::pearl;
static unsigned created, recorded, destroyed;
static bool fail_record;
static bool dense;
cudaError_t f::launch_fullk(const std::int8_t*, const std::int8_t*, std::uint32_t*,
                            std::int32_t*, Shape, cudaStream_t) {
    assert(dense);
    return cudaSuccess;
}
static int handles[6];

extern "C" {
cudaError_t __wrap_cudaEventCreate(cudaEvent_t* out) {
    assert(created < 6);
    *out = reinterpret_cast<cudaEvent_t>(&handles[created++]);
    return cudaSuccess;
}
cudaError_t __wrap_cudaEventRecord(cudaEvent_t mark, cudaStream_t) {
    assert(recorded < created && mark == reinterpret_cast<cudaEvent_t>(&handles[recorded]));
    if (recorded == 4 && std::exchange(fail_record, false)) return cudaErrorUnknown;
    ++recorded;
    return cudaSuccess;
}
cudaError_t __wrap_cudaEventElapsedTime(float* out, cudaEvent_t, cudaEvent_t) {
    assert(!pending);
    *out = 0;
    return cudaSuccess;
}
cudaError_t __wrap_cudaEventDestroy(cudaEvent_t) {
    ++destroyed;
    return cudaSuccess;
}
}

namespace {
using namespace rowuse;
constexpr auto unset = h::HostSubmission::Clock::time_point{};
enum class Case { normal, sampled, disabled, hit, past_end, alloc, copy, mark,
                  sync, hold, hold_sync, replaced, last };

struct Trial {
    Case mode;
    const Request& r;
    const PreparedInput& prepared;
    Buffer& scratch;
    h::HostSubmission issue{};
    RowForecast forecast{};
    unsigned calls = 0;
    std::atomic<bool> pause{false}, returned{false};
};

void predict(void* ptr) noexcept {
    auto& t = *static_cast<Trial*>(ptr);
    assert(++t.calls == 1 && staging && pending == staging + offset);
    assert(t.issue.marks[h::HostSubmission::sync] != unset);
    assert(t.issue.marks[h::HostSubmission::done] == unset);
    assert(recorded == (t.mode == Case::sampled ? 5u : 0u));
    const bool ready = t.forecast.prepare(t.r, t.prepared.signal_stamp, ticket, t.scratch);
    assert(ready == (t.mode != Case::last));
    if (t.mode == Case::hold || t.mode == Case::hold_sync) {
        // Test rendezvous only. Never wait for suspend_compute to finish here.
        t.pause.store(true);
        const auto limit = std::chrono::steady_clock::now() + std::chrono::seconds(2);
        while (!h::compute_suspended()) {
            assert(std::chrono::steady_clock::now() < limit);
            std::this_thread::yield();
        }
        assert(!t.returned.load() && pending);
    }
}

f::Input panel(const PreparedInput& a) {
    auto x = a.noisy;
    x.device_jackpot = x.device_fuse_a = true;
    x.signal_a = a.signal_a;
    x.signal_stamp = a.signal_stamp;
    x.signal_attempt = a.signal_attempt;
    x.signal_rows = a.mutation_rows;
    x.changed_row = a.changed_row;
    x.a_noise_seed = a.a_noise_seed;
    return x;
}

// One local owner can carry a forecast across a completed miss only.
f::Result run(Trial& t, const f::Input& x, bool sampled) {
    h::CudaSample sample{};
    try {
        auto y = h::detail::compute_pending_winner(x, 0, sampled ? &sample : nullptr,
            &t.issue, t.mode == Case::disabled ? nullptr : predict, &t);
        if (!y.jackpot_evaluated || y.jackpot_hit || t.mode == Case::replaced ||
            h::compute_suspended()) t.forecast = {};
        return y;
    } catch (...) {
        t.forecast = {};
        throw;
    }
}

void unpinned() {
    f::Input x{};
    x.shape = {128, 128};
    x.a.resize(128 * width);
    x.bt.resize(128 * width);
    x.device_jackpot = true;
    dense = true;
    expect_slot = false;
    result = miss;
    auto unexpected = [](void*) noexcept { std::abort(); };
    const auto out = h::detail::compute_pending_winner(x, 0, nullptr, nullptr, unexpected, nullptr);
    assert(out.jackpot_evaluated && !out.jackpot_hit && !staging && !pending);
    dense = false;
    h::suspend_compute();
    h::resume_compute();
}

void exercise(Case mode) {
    auto r = initial(1 + static_cast<int>(mode));
    if (mode == Case::last) r.attempt_index = max_attempts - 1;
    auto a = prepare_zero_b(r);
    const auto x = panel(a);
    Buffer scratch(rows * width);
    Trial t{mode, r, a, scratch};
    const bool hold = mode == Case::hold || mode == Case::hold_sync;
    const bool sampled = mode == Case::sampled || mode == Case::mark;
    const bool early = mode == Case::alloc || mode == Case::copy || mode == Case::mark;
    const bool broken_sync = mode == Case::sync || mode == Case::hold_sync;
    const bool expect_error = early || broken_sync || mode == Case::past_end;
    result = mode == Case::hit ? f::tile_count(shape) - 1 :
        mode == Case::past_end ? f::tile_count(shape) : miss;
    expect_slot = true;
    fail_alloc = mode == Case::alloc;
    fail_copy = mode == Case::copy;
    fail_record = mode == Case::mark;
    fail_sync = broken_sync;
    created = recorded = destroyed = 0;
    const auto before = syncs;
    std::thread controller;
    if (hold) controller = std::thread([&] {
        while (!t.pause.load()) std::this_thread::yield();
        h::suspend_compute(true);
        assert(!pending && !staging && frees == allocations && syncs > before);
        t.returned.store(true);
    });
    bool failed = false;
    try {
        auto y = run(t, x, sampled);
        assert(!expect_error && y.jackpot_evaluated && y.jackpot_hit == (mode == Case::hit));
        if (y.jackpot_hit) {
            assert(y.winner && y.jackpot_row == 1528 && y.jackpot_col == 5104);
            assert(y.winner->words.back() == 0x5a5a5a5au);
        }
    } catch (const std::runtime_error&) { failed = true; }
    if (hold) {
        controller.join();
        assert(t.returned.load() && h::compute_suspended() && !h::ComputeLease(true));
        h::resume_compute();
    }
    assert(failed == expect_error && !pending && destroyed == created);
    assert(!fail_alloc && !fail_copy && !fail_record && !fail_sync);
    assert(t.calls == (early || mode == Case::disabled ? 0u : 1u));
    if (broken_sync) assert(syncs >= before + 2);
    assert((t.issue.marks[h::HostSubmission::done] == unset) == (early || broken_sync));

    // The original panel must still be usable even after a hit or a lost forecast.
    const auto winner = materialize_proof_panel(a, a.changed_row / 8 * 8, cols - 16);
    assert(winner.shape.rows == 16 && winner.shape.cols == 16);
    const bool use = mode == Case::normal || mode == Case::sampled;
    assert(t.forecast.valid == use);
    if (use) {
        const auto row = t.forecast.row;
        const auto bytes = t.forecast.row_bytes;
        ++r.attempt_index;
        unsigned controls = 0;
        auto next = prepare_zero_b_forecast(r, [&] {
            ++controls;
            assert(t.forecast.valid == (controls == 1));
        }, t.forecast, ticket);
        assert(!t.forecast.valid && controls >= 2 && next.changed_row == row);
        assert(next.signal_stamp == a.signal_stamp && next.signal_attempt == 1);
        assert(next.signal_a.size() == bytes.size() &&
               std::equal(bytes.begin(), bytes.end(), next.signal_a.begin()));
    }
    h::suspend_compute();
    assert(frees == allocations && !staging);
    h::resume_compute();
}
}
int main() {
    for (auto mode : {Case::alloc, Case::normal, Case::sampled, Case::disabled, Case::hit,
                      Case::past_end, Case::copy, Case::mark, Case::sync, Case::hold,
                      Case::hold_sync, Case::replaced, Case::last}) exercise(mode);
    unpinned();
    std::puts("PASS 14 host scenarios, simulated CUDA readback");
}
