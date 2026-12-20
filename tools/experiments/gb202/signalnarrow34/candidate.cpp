// SPDX-License-Identifier: MIT
// Compare narrow deferred attempt-63 preservation across independent preparation.
#include "neuro/pearl_input.hpp"
#include "fixtures/pearl_golden.hpp"
#include "cp_noise.h"

#include <algorithm>
#include <array>
#include <cstdint>
#include <iostream>
#include <memory>
#include <stdexcept>
#include <string>
#include <vector>

namespace {
using neuro::pearl::Digest;
using neuro::pearl::PreparedInput;
using neuro::pearl::Request;
using Seed = neuro::pearl::Digest;
std::size_t checks = 0;

void require(bool condition, const std::string& message) {
    if (!condition) throw std::runtime_error(message);
    ++checks;
}
template <typename F>
void expect_invalid(F&& action, const std::string& reason) {
    try { action(); }
    catch (const std::invalid_argument& error) {
        require(error.what() == reason, "unexpected rejection: " + std::string(error.what()));
        return;
    }
    throw std::runtime_error("expected rejection: " + reason);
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
enum class Form { full, row, empty };

PreparedInput previous_attempt(Form form) {
    constexpr auto last = neuro::pearl::max_attempts - 1;
    const auto request = request_for(neuro::pearl_golden::fixed_seed, last);
    if (form != Form::full)
        (void)neuro::pearl::prepare_zero_b(request_for(neuro::pearl_golden::fixed_seed, last - 1));
    auto previous = neuro::pearl::prepare_zero_b(request);
    if (form == Form::empty) previous = neuro::pearl::prepare_zero_b(request);
    return previous;
}
void set_donor_config() {
    pearl_set_cutlass_fused(0);
    pearl_set_contiguous_tiles(1);
    pearl_set_contiguous_tile_shape(neuro::fullk::hash_rows, neuro::fullk::hash_cols);
}

using Bytes = std::vector<std::int8_t>;
constexpr std::size_t row_bytes = neuro::fullk::inner;
constexpr std::size_t a_bytes = 1536 * row_bytes;
constexpr std::size_t bt_bytes = 5120 * row_bytes;

struct Control {
    Bytes signal, bt;
    std::shared_ptr<const Bytes> held_bt;
    std::uint64_t bt_stamp;
    std::vector<int> history;
    neuro::fullk::Input panel;
    neuro::fullk::Result arithmetic;
};

// Only the copy passed to materialize may grow into a full matrix.
Control control_for(PreparedInput previous) {
    Control c;
    neuro::pearl::copy_cached_signal(previous.signal_stamp, previous.signal_attempt, c.signal);
    c.bt_stamp = previous.noisy.bt_resident_stamp;
    neuro::pearl::copy_cached_noisy_bt(c.bt_stamp, c.bt);
    c.held_bt = neuro::pearl::snapshot_cached_noisy_bt(c.bt_stamp, bt_bytes);
    c.history = previous.mutation_rows;
    require(c.signal.size() == a_bytes && c.bt.size() == bt_bytes &&
            c.bt.data() != c.held_bt->data() && c.bt == *c.held_bt, "invalid baseline storage");
    c.panel = neuro::pearl::materialize_proof_panel(previous, 24, 32);
    c.arithmetic = neuro::fullk::reference(c.panel);
    return c;
}

void check_bt(const Control& c) {
    Bytes current;
    neuro::pearl::copy_cached_noisy_bt(c.bt_stamp, current);
    const auto snapshot = neuro::pearl::snapshot_cached_noisy_bt(c.bt_stamp, bt_bytes);
    require(c.bt == current && c.bt == *c.held_bt && c.bt == *snapshot, "Bt bytes changed");
}

void check_input(const PreparedInput& p, Form form, const Control& c) {
    require(p.signal_stamp && p.signal_attempt == 63 && p.noisy.bt_resident_stamp == c.bt_stamp &&
            p.mutation_rows.size() == 64 && p.mutation_rows == c.history &&
            p.changed_row == p.mutation_rows.back() && p.changed_row >= 0 && p.changed_row < 1536,
            "wrong previous identity or history");
    if (form == Form::full)
        require(p.signal_a == c.signal, "local full reload bytes changed");
    else if (form == Form::row)
        require(p.signal_a.size() == row_bytes && std::equal(p.signal_a.begin(), p.signal_a.end(),
                c.signal.begin() + p.changed_row * row_bytes), "narrow row mismatch");
    else
        require(p.signal_a.empty(), "repeat should require a cache reload");
}

void require_resident(PreparedInput previous, Form form, const Control& c) {
    check_input(previous, form, c);
    Bytes reload;
    neuro::pearl::copy_cached_signal(previous.signal_stamp, previous.signal_attempt, reload);
    require(reload == c.signal, "cached A differs");
    const auto panel = neuro::pearl::materialize_proof_panel(previous, 24, 32);
    const auto arithmetic = neuro::fullk::reference(panel);
    require(previous.signal_a == c.signal && panel.shape.rows == 16 && panel.shape.cols == 16 &&
            panel.a == c.panel.a && panel.bt == c.panel.bt &&
            arithmetic.transcript == c.arithmetic.transcript && arithmetic.final_c == c.arithmetic.final_c,
            "restored A, panel or CPU reference differs");
    check_bt(c);
}

void require_stale(PreparedInput previous, Form form, const Control& c) {
    check_input(previous, form, c);
    expect_invalid([&] {
        Bytes bytes;
        neuro::pearl::copy_cached_signal(previous.signal_stamp, previous.signal_attempt, bytes);
    }, "deferred signal is not in the process cache");
    expect_invalid([&] { (void)neuro::pearl::materialize_proof_panel(previous, 24, 32); },
                   "proof panel signal differs from the current attempt");
    check_bt(c);
}

struct Slot {
    Digest job_key{};
    Digest commitment_a{};
    Digest commitment_b{};
    Digest a_noise_seed{};
    Digest b_noise_seed{};
    Digest row_seed{};
    neuro::fullk::Shape shape{};
    int changed_row = -1;
    std::vector<int> mutation_rows;
    std::vector<std::int8_t> signal;
    std::uint64_t bt_stamp = 0;
    std::unique_ptr<PearlMatrixHash, decltype(&pearl_matrix_hash_free)> hash{nullptr, &pearl_matrix_hash_free};
};
Slot independent_next(const Request& request, const PreparedInput& previous) {
    Slot slot;
    slot.shape = request.shape;
    slot.signal.assign(static_cast<std::size_t>(request.shape.rows) * neuro::fullk::inner, 0);
    set_donor_config();
    pearl_job_key(request.header.data(), neuro::pearl::header_bytes, slot.job_key.data());
    require(slot.job_key == previous.job_key, "independent forecast changed job key");
    slot.row_seed = neuro::pearl::derive_row_seed(request.seed, 0);
    if (pearl_fill_random_a_row(slot.row_seed.data(), neuro::pearl::attempt_seed_bytes,
                                request.shape.rows, neuro::fullk::inner,
                                slot.signal.data(), &slot.changed_row) != 0 ||
        slot.changed_row < 0 || slot.changed_row >= request.shape.rows)
        throw std::runtime_error("independent row preparation failed");
    slot.mutation_rows.push_back(slot.changed_row);
    slot.hash.reset(pearl_matrix_hash_create());
    if (!slot.hash || pearl_matrix_hash_digest(slot.hash.get(), slot.signal.data(), slot.signal.size(),
                                               slot.job_key.data(), nullptr, 0,
                                               slot.commitment_a.data(), nullptr) != 0)
        throw std::runtime_error("independent commitment failed");
    slot.commitment_b = previous.commitment_b;
    pearl_derive_noise_seeds(slot.job_key.data(), slot.commitment_a.data(), slot.commitment_b.data(),
                             static_cast<std::uint32_t>(request.shape.rows),
                             static_cast<std::uint32_t>(request.shape.cols), request.cert_version == 3,
                             slot.b_noise_seed.data(), slot.a_noise_seed.data());
    require(slot.b_noise_seed == previous.b_noise_seed, "independent forecast changed noisy Bt seed");
    slot.bt_stamp = previous.noisy.bt_resident_stamp;
    return slot;
}
std::vector<std::int8_t> narrow_row(const Slot& slot) {
    const auto* begin = slot.signal.data() + static_cast<std::size_t>(slot.changed_row) * neuro::fullk::inner;
    return {begin, begin + neuro::fullk::inner};
}
void compare_next(const Slot& slot, const PreparedInput& expected) {
    std::vector<std::int8_t> cached;
    neuro::pearl::copy_cached_signal(expected.signal_stamp, expected.signal_attempt, cached);
    require(slot.shape.rows == expected.noisy.shape.rows && slot.shape.cols == expected.noisy.shape.cols &&
            slot.job_key == expected.job_key && slot.commitment_a == expected.commitment_a &&
            slot.commitment_b == expected.commitment_b && slot.a_noise_seed == expected.a_noise_seed &&
            slot.b_noise_seed == expected.b_noise_seed && slot.row_seed == expected.row_seed,
            "independent next-series identity differs from adapter");
    require(slot.signal == cached && narrow_row(slot) == expected.signal_a &&
            slot.changed_row == expected.changed_row && slot.mutation_rows == expected.mutation_rows &&
            slot.bt_stamp == expected.noisy.bt_resident_stamp && expected.signal_attempt == 0,
            "independent next-series bytes or metadata differ from adapter");
}

enum class Transition { ordinary, reset, independent };

void exercise(Form form, Transition transition, const Control& baseline) {
    const auto previous = previous_attempt(form);
    require_resident(previous, form, baseline);
    if (transition == Transition::reset) {
        require(neuro::pearl::reset_finished_signal(previous.signal_stamp), "finished reset failed");
        require(!neuro::pearl::reset_finished_signal(previous.signal_stamp), "stale reset accepted");
    } else {
        const auto request = request_for(next_seed(), 0);
        std::unique_ptr<Slot> forecast;
        if (transition == Transition::independent) {
            forecast = std::make_unique<Slot>(independent_next(request, previous));
            require_resident(previous, form, baseline);
        }
        const auto next = neuro::pearl::prepare_zero_b(request);
        require(next.signal_stamp && next.signal_stamp != previous.signal_stamp &&
                next.signal_attempt == 0 && next.signal_a.size() == row_bytes &&
                next.commitment_b == previous.commitment_b && next.b_noise_seed == previous.b_noise_seed &&
                next.noisy.bt_resident_stamp == baseline.bt_stamp, "ordinary transition mismatch");
        if (forecast) compare_next(*forecast, next);
    }
    require_stale(previous, form, baseline);
}

} // namespace

int main() {
    const auto baseline = control_for(previous_attempt(Form::full));
    // The full case must be a jump, not another request for index 63.
    for (auto form : {Form::row, Form::empty, Form::full})
        for (auto transition : {Transition::ordinary, Transition::reset, Transition::independent})
            exercise(form, transition, baseline);
    std::cout << "PASS " << checks << " signalnarrow34 checks, 3 input forms x 3 transitions\n";
}
