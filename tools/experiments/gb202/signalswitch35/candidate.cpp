// SPDX-License-Identifier: MIT
// Switch independent SignalCommitment owners without moving A or its hash tree.
#include "neuro/pearl_input.hpp"
#include "fixtures/pearl_golden.hpp"
#include "cp_noise.h"

#include <algorithm>
#include <cstdint>
#include <iostream>
#include <memory>
#include <stdexcept>
#include <string>
#include <vector>
#include "pearl_input.cpp"

namespace {
using neuro::pearl::PreparedInput;
using neuro::pearl::Request;
constexpr std::size_t a_bytes = 1536 * neuro::fullk::inner;
constexpr std::size_t bt_bytes = 5120 * neuro::fullk::inner;
using Seed = neuro::pearl::Digest;
std::size_t checks = 0;

void require(bool condition, const std::string& message) {
    if (!condition) throw std::runtime_error(message);
    ++checks;
}
template <typename F>
void expect_invalid(F&& action, const std::string& message) {
    try { action(); }
    catch (const std::invalid_argument& error) {
        require(message == error.what(), "unexpected error: " + std::string(error.what()));
        return;
    }
    throw std::runtime_error("expected rejection: " + message);
}

Request request_for(const Seed& seed, std::uint32_t index) {
    Request request;
    request.shape = {1536, 5120};
    request.header.assign(neuro::pearl_golden::fixed_header.begin(), neuro::pearl_golden::fixed_header.end());
    request.seed.assign(seed.begin(), seed.end());
    request.cert_version = 3;
    request.attempt_index = index;
    request.defer_a_noise = request.narrow_deferred = true;
    return request;
}
Seed next_seed() {
    auto seed = neuro::pearl_golden::fixed_seed;
    seed.back() ^= 0x80;
    return seed;
}
Seed other_seed() {
    auto seed = next_seed();
    seed.front() ^= 1;
    return seed;
}
PreparedInput previous_attempt() {
    const auto before = neuro::pearl::prepare_zero_b(
        request_for(neuro::pearl_golden::fixed_seed, neuro::pearl::max_attempts - 2));
    (void)before;
    auto previous = neuro::pearl::prepare_zero_b(
        request_for(neuro::pearl_golden::fixed_seed, neuro::pearl::max_attempts - 1));
    require(previous.signal_a.size() == neuro::fullk::inner && previous.signal_attempt == neuro::pearl::max_attempts - 1,
            "ordinary 62 to 63 did not return one 4096-byte row");
    std::vector<std::int8_t> full;
    neuro::pearl::copy_cached_signal(previous.signal_stamp, previous.signal_attempt, full);
    require(previous.mutation_rows.size() == neuro::pearl::max_attempts &&
            previous.changed_row == previous.mutation_rows.back() && previous.changed_row >= 0 &&
            previous.changed_row < 1536 && full.size() == a_bytes, "invalid previous row history");
    const auto* begin = full.data() + static_cast<std::size_t>(previous.changed_row) * neuro::fullk::inner;
    require(std::equal(previous.signal_a.begin(), previous.signal_a.end(), begin),
            "narrow row differs from the cached full signal");
    return previous;
}

struct Control {
    std::vector<std::int8_t> signal;
    std::vector<std::int8_t> bt;
    std::uint64_t bt_stamp = 0;
    neuro::fullk::Input panel;
    neuro::fullk::Result arithmetic;
};
Control control_for(PreparedInput previous) {
    Control control;
    neuro::pearl::copy_cached_signal(previous.signal_stamp, previous.signal_attempt, control.signal);
    control.bt_stamp = previous.noisy.bt_resident_stamp;
    neuro::pearl::copy_cached_noisy_bt(control.bt_stamp, control.bt);
    require(control.signal.size() == a_bytes && control.bt.size() == bt_bytes, "wrong control size");
    control.panel = neuro::pearl::materialize_proof_panel(previous, 24, 32);
    require(previous.signal_a == control.signal, "restored A differs from cache");
    control.arithmetic = neuro::fullk::reference(control.panel);
    return control;
}
void require_same_control(const Control& expected, const Control& actual) {
    require(expected.signal == actual.signal && expected.bt_stamp == actual.bt_stamp && expected.bt == actual.bt,
            "previous signal or Bt differs");
    require(expected.panel.a == actual.panel.a && expected.panel.bt == actual.panel.bt &&
            expected.arithmetic.transcript == actual.arithmetic.transcript &&
            expected.arithmetic.final_c == actual.arithmetic.final_c,
            "previous panel or real arithmetic differs");
}
void require_stale(PreparedInput& previous) {
    expect_invalid([&] {
        std::vector<std::int8_t> bytes;
        neuro::pearl::copy_cached_signal(previous.signal_stamp, previous.signal_attempt, bytes);
    }, "deferred signal is not in the process cache");
    expect_invalid([&] { (void)neuro::pearl::materialize_proof_panel(previous, 24, 32); },
                   "proof panel signal differs from the current attempt");
}

struct Expected {
    Request request;
    PreparedInput prepared;
    Control control;
};
Expected capture_next(const Request& request) {
    Expected expected{request, neuro::pearl::prepare_zero_b(request), {}};
    expected.control = control_for(expected.prepared);
    require(expected.prepared.signal_a.size() == neuro::fullk::inner,
            "fresh next-series attempt did not return one row");
    return expected;
}
void compare_next(const Expected& expected, std::uint64_t stamp) {
    auto current = neuro::pearl::prepare_zero_b(expected.request);
    require_same_control(expected.control, control_for(current));
    require(current.job_key == expected.prepared.job_key && current.commitment_a == expected.prepared.commitment_a &&
            current.commitment_b == expected.prepared.commitment_b && current.a_noise_seed == expected.prepared.a_noise_seed &&
            current.b_noise_seed == expected.prepared.b_noise_seed && current.row_seed == expected.prepared.row_seed,
            "switched next-series identity differs from stock control");
    require(current.changed_row == expected.prepared.changed_row &&
            current.mutation_rows == expected.prepared.mutation_rows &&
            current.noisy.bt_resident_stamp == expected.prepared.noisy.bt_resident_stamp &&
            current.signal_attempt == expected.prepared.signal_attempt && current.signal_stamp == stamp,
            "switched next-series bytes, history or fresh stamp differs");
    require(current.signal_a == expected.prepared.signal_a && current.signal_bt.empty() &&
            current.noisy.a.empty() && current.noisy.bt.empty(), "wrong narrow next-series result");
}
} // namespace

namespace neuro::pearl {
struct Forecast {
    std::unique_ptr<SignalCommitment> owner;
    std::uint64_t previous_stamp;
    std::uint64_t bt_stamp;
    Digest bt_seed;
};

// Both callers hold donor_config_mutex. Validate lengths before using the donor.
struct Target {
    Digest job{};
    Digest seed{};
};
Target target_for(const Request& request) {
    validate_request(request);
    if (!request.defer_a_noise || !request.narrow_deferred || request.cert_version != 3 ||
        request.attempt_index != 0 || request.shape.rows != 1536 || request.shape.cols != 5120)
        throw std::invalid_argument("expected narrow compact v3 attempt zero");
    Target target;
    pearl_set_cutlass_fused(0);
    pearl_set_contiguous_tiles(1);
    pearl_set_contiguous_tile_shape(fullk::hash_rows, fullk::hash_cols);
    pearl_job_key(request.header.data(), header_bytes, target.job.data());
    std::copy(request.seed.begin(), request.seed.end(), target.seed.begin());
    return target;
}
bool previous_ready(ProcessCache& cache, const Target& next) {
    const auto& a = cache.active_signal();
    const auto& b = cache.zero_b;
    const auto& bt = cache.noise_b;
    return valid_mutations(a) && a.attempt == max_attempts - 1 && a.stamp &&
           a.job_key == next.job && a.seed != next.seed && a.rows == 1536 &&
           a.signal.size() == a_bytes && a.changed_row == a.mutation_rows.back() &&
           b.ready && b.job_key == next.job && b.bytes == bt_bytes &&
           bt.ready && bt.stamp && bt.job_key == next.job && bt.cols == 5120 && bt.salted &&
           bt.bytes().size() == bt_bytes;
}
Forecast make_pending(const Request& request) {
    std::lock_guard<std::mutex> lock(donor_config_mutex);
    const auto target = target_for(request);
    auto& cache = process_cache();
    if (!previous_ready(cache, target))
        throw std::invalid_argument("expected previous A63 and matching Bt");
    auto pending = std::make_unique<SignalCommitment>();
    // Use the ordinary preparation and stamp sequence on an independent owner.
    replay_signal(*pending, request, target.job, target.seed);
    if (!pending->hash || !valid_mutations(*pending) || pending->signal.size() != a_bytes)
        throw std::runtime_error("independent slot is not ready");
    return {std::move(pending), cache.active_signal().stamp, cache.noise_b.stamp,
            cache.noise_b.b_noise_seed};
}

bool adopt_pending(Forecast& slot, const Request& expected, std::uint64_t previous_stamp, bool cancel) {
    std::lock_guard<std::mutex> lock(donor_config_mutex);
    auto pending = std::move(slot.owner);  // One decision, including cancellation or refusal.
    if (cancel || !pending || slot.previous_stamp != previous_stamp) return false;
    Target target;
    try {
        target = target_for(expected);
    } catch (const std::invalid_argument&) {
        return false;
    }
    auto& cache = process_cache();
    if (!previous_ready(cache, target) || cache.active_signal().stamp != previous_stamp ||
        cache.noise_b.stamp != slot.bt_stamp || cache.noise_b.b_noise_seed != slot.bt_seed ||
        !same_signal(*pending, target.job, target.seed, expected.shape.rows) ||
        !pending->stamp || pending->stamp == previous_stamp || !pending->hash ||
        pending->attempt != 0 || !valid_mutations(*pending) || pending->row_seed != target.seed ||
        pending->changed_row != pending->mutation_rows.back() || pending->signal.size() != a_bytes)
        return false;
    cache.unread_stamp = pending->stamp;
    cache.signal = std::move(pending);
    return true;
}

struct Identity {
    const SignalCommitment* owner = nullptr;
    const std::int8_t* bytes = nullptr;
    PearlMatrixHash* hash = nullptr;
    std::uint64_t stamp = 0;
    std::uint32_t attempt = 0;
    std::vector<std::int8_t> signal;
};
Identity identity() {
    std::lock_guard<std::mutex> lock(donor_config_mutex);
    const auto& active = neuro::pearl::process_cache().active_signal();
    return Identity{&active, active.signal.data(), active.hash, active.stamp, active.attempt, active.signal};
}
void require_same_identity(const Identity& left, const Identity& right) {
    require(left.owner == right.owner && left.bytes == right.bytes && left.hash == right.hash &&
            left.stamp == right.stamp && left.attempt == right.attempt && left.signal == right.signal,
            "rejected adoption changed the active owner, array, tree, stamp or bytes");
}
} // namespace neuro::pearl
namespace {
void check_switch() {
    using namespace neuro::pearl;
    const auto next = request_for(next_seed(), 0);
    auto previous = previous_attempt();
    const auto baseline = control_for(previous);
    const auto expected0 = capture_next(next);
    const auto expected1 = capture_next(request_for(next_seed(), 1));
    require(expected0.prepared.signal_stamp == expected1.prepared.signal_stamp,
            "stock resume changed the signal stamp");

    previous = previous_attempt();
    const auto before = identity();
    const auto calls = digest_calls;
    auto pending = make_pending(next);
    require(digest_calls == calls + 1, "forecast did not prepare exactly once");
    require_same_identity(before, identity());
    require_same_control(baseline, control_for(previous));
    require(previous.signal_a.size() == neuro::fullk::inner, "materialization changed the caller's A63");
    const auto* object = pending.owner.get();
    const auto* array = object->signal.data();
    const auto* tree = object->hash;
    const auto stamp = object->stamp;
    require(stamp && stamp != previous.signal_stamp && stamp != expected0.prepared.signal_stamp,
            "forecast stamp reused");
    require(adopt_pending(pending, next, previous.signal_stamp, false), "valid switch rejected");
    require(!pending.owner && !adopt_pending(pending, next, previous.signal_stamp, false), "switch replayed");
    const auto adopted = identity();
    require(adopted.owner == object && adopted.bytes == array && adopted.hash == tree &&
            adopted.signal == expected0.control.signal && adopted.stamp == stamp && adopted.attempt == 0,
            "switch changed the owner, A array, tree or contents");
    require_stale(previous);
    compare_next(expected0, stamp);
    const auto repeat = prepare_zero_b(next);
    require(repeat.signal_a.empty() && repeat.signal_stamp == stamp && repeat.signal_attempt == 0,
            "A0 row was delivered twice");
    require(digest_calls == calls + 1, "switch or A0 repeated the digest");
    compare_next(expected1, stamp);
    const auto resumed = identity();
    require(resumed.owner == object && resumed.bytes == array && resumed.hash == tree &&
            resumed.stamp == stamp && resumed.attempt == 1 && digest_calls == calls + 2,
            "A1 did not resume the same owner with exactly one update");
    expect_invalid([&] { (void)make_pending(next); }, "expected previous A63 and matching Bt");
}

void check_rejections() {
    using namespace neuro::pearl;
    const auto next = request_for(next_seed(), 0);
    const auto previous = previous_attempt();
    const auto baseline = control_for(previous);
    const auto before = identity();
    auto reject = [&](const Request& expected, bool cancel = false) {
        auto slot = make_pending(next);
        require(!adopt_pending(slot, expected, before.stamp, cancel), "bad switch accepted");
        require(!slot.owner && !adopt_pending(slot, next, before.stamp, false), "rejected forecast reused");
        require_same_identity(before, identity());
        require_same_control(baseline, control_for(previous));
    };
    reject(next, true);
    reject(request_for(other_seed(), 0));
    reject(request_for(next_seed(), 1));
    auto mismatch = [&](auto change) {
        auto bad = next;
        change(bad);
        reject(bad);
        try {
            (void)make_pending(bad);
            throw std::runtime_error("invalid forecast request accepted");
        } catch (const std::invalid_argument&) {
            require_same_identity(before, identity());
        }
    };
    mismatch([](Request& r) { r.seed.pop_back(); });
    mismatch([](Request& r) { r.seed.push_back(1); });
    mismatch([](Request& r) { r.header.pop_back(); });
    mismatch([](Request& r) { r.header.front() ^= 1; });
    mismatch([](Request& r) { r.cert_version = 2; });
    mismatch([](Request& r) { r.defer_a_noise = false; });
    mismatch([](Request& r) { r.narrow_deferred = false; });
    mismatch([](Request& r) { r.shape.rows = 128; });
    mismatch([](Request& r) { r.shape.cols = 128; });
    mismatch([](Request& r) { r.attempt_index = 1; });
    expect_invalid([&] { (void)make_pending(request_for(neuro::pearl_golden::fixed_seed, 0)); },
                   "expected previous A63 and matching Bt");

    // Same attempt and same job on both sides. Test each stamp with a fresh slot.
    auto stale = make_pending(next);
    auto substitute = make_pending(next);
    const auto replacement = prepare_zero_b(request_for(other_seed(), max_attempts - 1));
    const auto active = identity();
    const auto control = control_for(replacement);
    require(before.attempt == active.attempt && before.stamp != active.stamp, "bad eviction control");
    for (auto* slot : {&stale, &substitute}) {
        const auto offered = slot == &stale ? before.stamp : active.stamp;
        require(!adopt_pending(*slot, next, offered, false) && !slot->owner, "stale forecast accepted");
        require_same_identity(active, identity());
        require_same_control(control, control_for(replacement));
    }
}
} // namespace

int main() {
    check_switch();
    check_rejections();
    std::cout << "PASS " << checks << " signalswitch35 checks, stable owners, A0/repeat/A1, one-shot decisions\n";
}
