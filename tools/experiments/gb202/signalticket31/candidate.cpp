// SPDX-License-Identifier: MIT
// Bind a prepared next-series signal to the actual Coordinator Ticket and MinerPlan.
#include "neuro/miner_ledger.hpp"
#include "neuro/pearl_input.hpp"
#include "fixtures/pearl_golden.hpp"
#include "fixtures/proof_golden.hpp"
#include "cp_noise.h"

#include <algorithm>
#include <array>
#include <chrono>
#include <cstdint>
#include <filesystem>
#include <iostream>
#include <memory>
#include <optional>
#include <stdexcept>
#include <string>
#include <vector>
#include <unistd.h>

namespace {
namespace fs = std::filesystem;
using neuro::host::AttemptOutcome;
using neuro::host::Compute;
using neuro::host::Coordinator;
using neuro::host::Job;
using neuro::host::MinerLedger;
using neuro::host::MinerPlan;
using neuro::host::Seed;
using neuro::host::Ticket;
using neuro::pearl::Digest;
using neuro::pearl::PreparedInput;
using neuro::pearl::Request;

std::size_t checks = 0;
void require(bool condition, const std::string& message) {
    if (!condition) throw std::runtime_error(message);
    ++checks;
}

Request request_for(const Job& job, const Seed& seed, std::uint32_t index) {
    Request request;
    request.shape = job.shape;
    request.header.assign(job.header.begin(), job.header.end());
    request.seed.assign(seed.begin(), seed.end());
    request.cert_version = job.cert_version;
    request.attempt_index = index;
    return request;
}
void set_donor_config() {
    pearl_set_cutlass_fused(0);
    pearl_set_contiguous_tiles(1);
    pearl_set_contiguous_tile_shape(neuro::fullk::hash_rows, neuro::fullk::hash_cols);
}

struct Slot {
    Slot() = default;
    Slot(const Slot&) = delete;
    Slot& operator=(const Slot&) = delete;
    Ticket ticket;
    MinerPlan plan;
    Digest job_key{};
    Digest commitment_a{};
    Digest commitment_b{};
    Digest a_noise_seed{};
    Digest b_noise_seed{};
    Digest row_seed{};
    int changed_row = -1;
    std::vector<int> mutation_rows;
    std::vector<std::int8_t> signal;
    std::uint64_t signal_stamp = 0;
    std::uint64_t bt_stamp = 0;
    PearlMatrixHash* hash = nullptr;
    ~Slot() { pearl_matrix_hash_free(hash); }
};

class Forecast {
    static bool compatible_panel(const Job& job, const PreparedInput& previous) {
        return previous.noisy.shape.rows == job.shape.rows &&
               previous.noisy.shape.cols == job.shape.cols &&
               previous.noisy.bt.size() == static_cast<std::size_t>(job.shape.cols) * neuro::fullk::inner;
    }

public:
    void prepare(const Ticket& ticket, const MinerPlan& plan, const PreparedInput& previous) {
        require(!pending_, "an unclaimed forecast already exists");
        if (!ticket.job || plan.index != 0 || ticket.attempt)
            throw std::invalid_argument("forecast requires an unbound job and index zero");
        const auto request = request_for(*ticket.job, plan.seed, 0);
        if (!neuro::fullk::valid_panel(request.shape)) throw std::invalid_argument("invalid forecast shape");
        auto slot = spare_ ? std::move(spare_) : std::make_unique<Slot>();
        slot->ticket = ticket;
        slot->plan = plan;
        slot->signal.assign(static_cast<std::size_t>(request.shape.rows) * neuro::fullk::inner, 0);
        if (slot->hash) pearl_matrix_hash_invalidate(slot->hash);
        set_donor_config();
        pearl_job_key(request.header.data(), neuro::pearl::header_bytes, slot->job_key.data());
        if (slot->job_key != previous.job_key || !compatible_panel(*ticket.job, previous))
            throw std::invalid_argument("forecast job differs from previous data");
        slot->row_seed = neuro::pearl::derive_row_seed(request.seed, 0);
        if (pearl_fill_random_a_row(slot->row_seed.data(), neuro::pearl::attempt_seed_bytes,
                                    request.shape.rows, neuro::fullk::inner,
                                    slot->signal.data(), &slot->changed_row) != 0 ||
            slot->changed_row < 0 || slot->changed_row >= request.shape.rows)
            throw std::runtime_error("donor failed to prepare forecast row");
        slot->mutation_rows.assign(1, slot->changed_row);
        if (!slot->hash) slot->hash = pearl_matrix_hash_create();
        if (!slot->hash || pearl_matrix_hash_digest(slot->hash, slot->signal.data(), slot->signal.size(),
                                                    slot->job_key.data(), nullptr, 0,
                                                    slot->commitment_a.data(), nullptr) != 0)
            throw std::runtime_error("donor failed to commit forecast");
        slot->commitment_b = previous.commitment_b;
        pearl_derive_noise_seeds(slot->job_key.data(), slot->commitment_a.data(), slot->commitment_b.data(),
                                 static_cast<std::uint32_t>(request.shape.rows),
                                 static_cast<std::uint32_t>(request.shape.cols), request.cert_version == 3,
                                 slot->b_noise_seed.data(), slot->a_noise_seed.data());
        if (slot->b_noise_seed != previous.b_noise_seed)
            throw std::invalid_argument("forecast requires different noisy Bt");
        slot->bt_stamp = previous.noisy.bt_resident_stamp;
        slot->signal_stamp = next_stamp();
        pending_ = std::move(slot);
    }

    bool matches(const Ticket& ticket, const MinerPlan& plan, const PreparedInput& previous) const {
        return pending_ && !ticket.attempt && ticket.generation == pending_->ticket.generation &&
               ticket.job == pending_->ticket.job && compatible_panel(*ticket.job, previous) &&
               plan.series == pending_->plan.series &&
               plan.index == pending_->plan.index && plan.seed == pending_->plan.seed &&
               previous.job_key == pending_->job_key && previous.commitment_b == pending_->commitment_b &&
               previous.b_noise_seed == pending_->b_noise_seed &&
               previous.noisy.bt_resident_stamp == pending_->bt_stamp;
    }

    std::unique_ptr<Slot> adopt(const Coordinator& coordinator, const Ticket& ticket,
                                const MinerPlan& plan, const PreparedInput& previous) {
        if (!coordinator.current(ticket) || !matches(ticket, plan, previous)) {
            cancel();
            return nullptr;
        }
        return std::move(pending_);
    }

    neuro::fullk::Input fuse_pending(const PreparedInput& previous) const {
        if (!pending_) return {};
        neuro::fullk::Input input;
        input.shape = pending_->ticket.job->shape;
        input.a.resize(pending_->signal.size());
        input.bt = previous.noisy.bt;
        std::vector<std::uint32_t> pairs(static_cast<std::size_t>(neuro::fullk::inner) * 2);
        pearl_build_perm_pairs_a(pending_->a_noise_seed.data(), neuro::fullk::inner,
                                 neuro::fullk::rank, pairs.data());
        std::array<std::int8_t, neuro::fullk::rank> uniform{};
        std::array<std::int8_t, neuro::fullk::inner> noise{};
        for (int row = 0; row < input.shape.rows; ++row) {
            pearl_fuse_noise_row_a_buf(row, neuro::fullk::inner, neuro::fullk::rank,
                                       pending_->a_noise_seed.data(), pairs.data(),
                                       pending_->signal.data() + static_cast<std::size_t>(row) * neuro::fullk::inner,
                                       input.a.data() + static_cast<std::size_t>(row) * neuro::fullk::inner,
                                       uniform.data(), noise.data());
        }
        return input;
    }

    void cancel() { recycle(std::move(pending_)); }
    bool pending() const { return static_cast<bool>(pending_); }
    const Slot* pending_address() const { return pending_.get(); }
    void recycle(std::unique_ptr<Slot> slot) {
        if (slot && !spare_) spare_ = std::move(slot);
    }

private:
    static std::uint64_t next_stamp() {
        static std::uint64_t value = 2000000;
        if (++value == 0) ++value;
        return value;
    }
    std::unique_ptr<Slot> pending_;
    std::unique_ptr<Slot> spare_;
};

struct Outcome {
    bool reserved = false;
    bool computed = false;
    neuro::fullk::Result arithmetic;
    std::unique_ptr<Slot> slot;
};

Outcome execute(Coordinator& coordinator, MinerLedger& ledger, Forecast& forecast,
                const Ticket& ticket, const MinerPlan& plan, const PreparedInput& previous,
                const Compute& compute) {
    Outcome outcome;
    if (!coordinator.current(ticket) || !forecast.matches(ticket, plan, previous)) {
        forecast.cancel();
        return outcome;
    }
    if (coordinator.series_complete(ticket)) coordinator.open_series(ticket);
    ledger.reserve_attempt(plan.series, plan.index);
    outcome.reserved = true;
    auto input = forecast.fuse_pending(previous);
    outcome.slot = forecast.adopt(coordinator, ticket, plan, previous);
    if (!outcome.slot) return outcome;
    outcome.arithmetic = compute(input);
    outcome.computed = true;
    return outcome;
}

Job make_job() {
    Job job;
    job.job_id = "signalticket31";
    job.header = neuro::pearl_golden::fixed_header;
    job.target = neuro::proof_golden::pool_target_be;
    job.cert_version = 3;
    job.shape = {128, 128};
    job.connection = 7;
    return job;
}

struct Case {
    Ticket ticket;
    MinerPlan first;
    MinerPlan next;
    PreparedInput previous;
};

Case make_case(Coordinator& coordinator, MinerLedger& ledger, const Job& job) {
    Case result;
    result.ticket = coordinator.publish(job);
    result.first = ledger.claim(job, false, false);
    for (std::uint32_t index = 0; index < neuro::pearl::max_attempts; ++index) {
        ledger.reserve_attempt(result.first.series, index);
        result.previous = neuro::pearl::prepare_zero_b(request_for(job, result.first.seed, index));
        if (index + 1 != neuro::pearl::max_attempts)
            ledger.finish(result.first.series, index, AttemptOutcome::miss);
    }
    const auto report = ledger.report_json();
    const auto bytes = ledger.bytes();
    const auto preview = ledger.preview_next_seed(job);
    require(preview && *preview != result.first.seed, "next seed preview failed");
    require(ledger.report_json() == report && ledger.bytes() == bytes, "preview mutated journal");
    result.next = MinerPlan{result.first.series + 1, *preview, 0};
    return result;
}

MinerPlan finish_and_claim(Coordinator& coordinator, MinerLedger& ledger, const Job& job, const Case& data) {
    ledger.finish(data.first.series, neuro::pearl::max_attempts - 1, AttemptOutcome::miss);
    coordinator.restore_progress(data.ticket, data.first.seed, neuro::pearl::max_attempts);
    auto claimed = ledger.claim(job, false, false);
    require(claimed.series == data.next.series && claimed.seed == data.next.seed && claimed.index == 0,
            "ordinary claim differs from preview");
    return claimed;
}

struct Found {
    PreparedInput input;
    neuro::fullk::Result arithmetic;
    neuro::proof::Tile tile{-1, -1};
    neuro::proof::Jackpot jackpot;
};

Found make_found(const Job& job) {
    Found found;
    found.input = neuro::pearl::prepare_zero_b(request_for(job, neuro::pearl_golden::fixed_seed, 0));
    found.arithmetic = neuro::fullk::reference(found.input.noisy);
    for (int row = 0; row < found.input.noisy.shape.rows && found.tile.row < 0; row += neuro::fullk::hash_rows) {
        for (int col = 0; col < found.input.noisy.shape.cols; col += neuro::fullk::hash_cols) {
            auto jackpot = neuro::proof::evaluate_tile(found.input, found.arithmetic, {row, col}, job.target);
            if (jackpot.meets_target) {
                found.tile = {row, col};
                found.jackpot = jackpot;
                break;
            }
        }
    }
    require(found.tile.row >= 0 && found.jackpot.meets_target, "independent fixture has no genuine winner");
    return found;
}

void check_found(const Found& found) {
    std::vector<std::int8_t> cached;
    neuro::pearl::copy_cached_signal(found.input.signal_stamp, found.input.signal_attempt, cached);
    require(cached == found.input.signal_a, "forecast invalidated the previous winning signal");
    const auto current = neuro::proof::evaluate_tile(found.input, found.arithmetic, found.tile,
                                                     neuro::proof_golden::pool_target_be);
    require(current.hash == found.jackpot.hash && current.meets_target,
            "forecast changed the previous winning arithmetic");
}

void compare_result(const Slot& slot, const neuro::fullk::Result& actual,
                    const Request& expected_request) {
    auto expected = neuro::pearl::prepare_zero_b(expected_request);
    const auto expected_arithmetic = neuro::fullk::reference(expected.noisy);
    require(slot.job_key == expected.job_key && slot.commitment_a == expected.commitment_a &&
            slot.commitment_b == expected.commitment_b && slot.a_noise_seed == expected.a_noise_seed &&
            slot.b_noise_seed == expected.b_noise_seed && slot.row_seed == expected.row_seed,
            "adopted signal identity differs from the real adapter");
    std::vector<std::int8_t> cached;
    neuro::pearl::copy_cached_signal(expected.signal_stamp, expected.signal_attempt, cached);
    require(slot.signal == cached && slot.changed_row == expected.changed_row &&
            slot.mutation_rows == expected.mutation_rows && slot.bt_stamp == expected.noisy.bt_resident_stamp,
            "adopted signal bytes or metadata differ from the real adapter");
    require(actual.transcript == expected_arithmetic.transcript && actual.final_c == expected_arithmetic.final_c,
            "real Compute callback differs from the stock prepared input");
}

int check_count() { return static_cast<int>(checks); }
} // namespace

int main(int argc, char** argv) {
    if (argc != 2) return 2;
    const auto root = fs::path(argv[1]) /
        ("run-" + std::to_string(std::chrono::steady_clock::now().time_since_epoch().count()) +
         "-" + std::to_string(::getpid()));
    fs::create_directories(root);
    const auto job = make_job();
    int compute_calls = 0;
    const Compute compute = [&](const neuro::fullk::Input& input) {
        ++compute_calls;
        return neuro::fullk::reference(input);
    };

    Coordinator coordinator;
    MinerLedger ledger(root / "ordinary.ledger", "signalticket31-ordinary");
    auto data = make_case(coordinator, ledger, job);
    const auto found = make_found(job);
    Forecast forecast;
    forecast.prepare(data.ticket, data.next, data.previous);
    require(compute_calls == 0, "forecast performed compute before claim");
    check_found(found);
    auto claimed = finish_and_claim(coordinator, ledger, job, data);

    // Every rejection must precede open_series and reserve_attempt. Retry on
    // the same ledger and ticket to detect consumption of the first index.
    const auto report = ledger.report_json();
    const auto bytes = ledger.bytes();
    const auto reject = [&](const Ticket& ticket, const MinerPlan& plan,
                            const PreparedInput& previous, const char* reason) {
        auto result = execute(coordinator, ledger, forecast, ticket, plan, previous, compute);
        require(!result.reserved && !result.computed && !result.slot && !forecast.pending() &&
                compute_calls == 0 && coordinator.series_complete(data.ticket) &&
                ledger.report_json() == report && ledger.bytes() == bytes, reason);
        forecast.prepare(data.ticket, data.next, data.previous);
    };

    auto wrong_ticket = data.ticket;
    ++wrong_ticket.generation;
    reject(wrong_ticket, claimed, data.previous, "wrong generation reached reservation");
    wrong_ticket = data.ticket;
    wrong_ticket.attempt = std::make_shared<const neuro::host::AttemptIdentity>(
        neuro::host::AttemptIdentity{claimed.seed, claimed.index});
    reject(wrong_ticket, claimed, data.previous, "attempt-bound ticket reached reservation");
    auto wrong_plan = claimed;
    wrong_plan.seed[0] ^= 1;
    reject(data.ticket, wrong_plan, data.previous, "wrong seed reached reservation");
    wrong_plan = claimed;
    ++wrong_plan.series;
    reject(data.ticket, wrong_plan, data.previous, "wrong series reached reservation");
    wrong_plan = claimed;
    ++wrong_plan.index;
    reject(data.ticket, wrong_plan, data.previous, "wrong index reached reservation");

    auto bad_input = data.previous;
    ++bad_input.noisy.shape.rows;
    reject(data.ticket, claimed, bad_input, "wrong rows reached reservation");
    bad_input.noisy.shape = job.shape;
    ++bad_input.noisy.shape.cols;
    reject(data.ticket, claimed, bad_input, "wrong columns reached reservation");
    bad_input.noisy.shape = job.shape;
    bad_input.noisy.bt.pop_back();
    reject(data.ticket, claimed, bad_input, "truncated Bt reached reservation");
    bad_input = data.previous;
    ++bad_input.noisy.bt_resident_stamp;
    reject(data.ticket, claimed, bad_input, "stale Bt stamp reached reservation");

    const auto* stable_slot = forecast.pending_address();
    const auto* stable_signal = stable_slot->signal.data();
    const auto generation = data.ticket.generation;
    auto ordinary = execute(coordinator, ledger, forecast, data.ticket, claimed, data.previous, compute);
    require(ordinary.reserved && ordinary.computed && compute_calls == 1 &&
            coordinator.current(data.ticket) && !coordinator.series_complete(data.ticket) &&
            data.ticket.generation == generation && ordinary.slot.get() == stable_slot &&
            ordinary.slot->signal.data() == stable_signal,
            "ordinary series lost Ticket identity or stable slot ownership");
    check_found(found);
    compare_result(*ordinary.slot, ordinary.arithmetic, request_for(job, claimed.seed, 0));

    Coordinator disconnected;
    MinerLedger reconnect_ledger(root / "disconnect.ledger", "signalticket31-disconnect");
    auto old = make_case(disconnected, reconnect_ledger, job);
    Forecast old_forecast;
    old_forecast.prepare(old.ticket, old.next, old.previous);
    claimed = finish_and_claim(disconnected, reconnect_ledger, job, old);
    const auto old_generation = old.ticket.generation;
    require(disconnected.disconnect(job.connection), "Coordinator disconnect failed");
    auto reissued = disconnected.publish(job);
    require(reissued.generation != old_generation && reissued.job != old.ticket.job,
            "reissue did not replace the actual Ticket generation");
    auto rejected = execute(disconnected, reconnect_ledger, old_forecast, reissued, claimed, old.previous, compute);
    require(!rejected.reserved && !rejected.computed && compute_calls == 1,
            "old forecast crossed disconnect or consumed the new MinerPlan");
    old_forecast.prepare(reissued, claimed, old.previous);
    auto accepted = execute(disconnected, reconnect_ledger, old_forecast, reissued, claimed, old.previous, compute);
    require(accepted.reserved && accepted.computed && compute_calls == 2 &&
            reissued.generation != old_generation,
            "rebound forecast failed after disconnect");
    compare_result(*accepted.slot, accepted.arithmetic, request_for(job, claimed.seed, 0));

    Coordinator cancelled;
    MinerLedger cancel_ledger(root / "cancel.ledger", "signalticket31-cancel");
    auto cancel_data = make_case(cancelled, cancel_ledger, job);
    Forecast cancelled_forecast;
    cancelled_forecast.prepare(cancel_data.ticket, cancel_data.next, cancel_data.previous);
    cancelled_forecast.cancel();
    claimed = finish_and_claim(cancelled, cancel_ledger, job, cancel_data);
    auto denied = execute(cancelled, cancel_ledger, cancelled_forecast, cancel_data.ticket,
                          claimed, cancel_data.previous, compute);
    require(!denied.reserved && !denied.computed && compute_calls == 2,
            "cancelled forecast reserved or computed work");
    cancelled_forecast.prepare(cancel_data.ticket, claimed, cancel_data.previous);
    auto recovered = execute(cancelled, cancel_ledger, cancelled_forecast, cancel_data.ticket,
                             claimed, cancel_data.previous, compute);
    require(recovered.reserved && recovered.computed && compute_calls == 3,
            "fresh forecast after cancellation failed");
    compare_result(*recovered.slot, recovered.arithmetic, request_for(job, claimed.seed, 0));

    std::cout << "PASS " << check_count() << " signalticket31 checks; ordinary generation unchanged; "
              << "disconnect generation changed; compute=" << compute_calls << "\n";
}
