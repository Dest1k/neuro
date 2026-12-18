// SPDX-License-Identifier: MIT
#include "neuro/mining_job.hpp"
#include "fixtures/pearl_golden.hpp"
#include "cp_noise.h"

#include <algorithm>
#include <cstdint>
#include <functional>
#include <iostream>
#include <sstream>
#include <stdexcept>
#include <string>
#include <vector>

namespace {
using namespace neuro;
using namespace neuro::host;

std::size_t checks = 0;
std::size_t computed = 0;
std::size_t cancelled = 0;
std::size_t rejected = 0;
std::vector<std::string> records;

void require(bool condition, const std::string& message) {
    if (!condition) throw std::runtime_error(message);
    ++checks;
}

Job make_job(int cols) {
    const auto& fixture = pearl_golden::fixtures.back();
    Job job;
    job.job_id = "offline-geo1-switch-v3";
    job.header = fixture.header;
    job.target[2] = 0x08;
    job.cert_version = fixture.cert_version;
    job.shape = {1536, cols};
    job.connection = 1;
    return job;
}

// Inspect the exact cached operands referenced by the callback. A replay of
// the admitted seed and index checks A independently of the ticket metadata.
void check_input(const fullk::Input& input, const Seed& seed, std::uint32_t index) {
    constexpr int k = fullk::inner;
    std::vector<std::int8_t> signal, bt;
    pearl::copy_cached_signal(input.signal_stamp, index, signal);
    pearl::copy_cached_noisy_bt(input.bt_resident_stamp, bt);
    require(bt.size() == std::size_t(input.shape.cols) * k, "wrong resident Bt width");
    require(input.bt.empty() || input.bt == bt, "provided Bt differs from resident bytes");
    std::vector<std::int8_t> reference(1536 * k);
    std::vector<int> rows;
    const std::vector<std::uint8_t> root(seed.begin(), seed.end());
    for (std::uint32_t i = 0; i <= index; ++i) {
        const auto derived = pearl::derive_row_seed(root, i);
        int row = -1;
        require(pearl_fill_random_a_row(derived.data(), pearl::attempt_seed_bytes,
                                        1536, k, reference.data(), &row) == 0,
                "cannot reconstruct the admitted signal");
        rows.push_back(row);
    }
    require(signal == reference && input.signal_rows == rows && input.changed_row == rows.back(),
            "signal or row history differs from the admitted attempt");
    // Narrow preparation can omit resident data, send one changed row,
    // or provide the complete matrix after a rewind.
    if (input.signal_a.size() == k) {
        const auto start = reference.begin() + std::size_t(rows.back()) * k;
        require(std::equal(input.signal_a.begin(), input.signal_a.end(), start),
                "provided row differs from the admitted signal");
    } else {
        require(input.signal_a.empty() || input.signal_a == reference,
                "provided matrix differs from the admitted signal");
    }
}

struct Observation {
    int before_prepare = 0;
    int after_prepare = 0;
    int before_compute = 0;
    int after_compute = 0;
    int admissions = 0;
    int computes = 0;
    Ticket bound;
};

Result execute(Coordinator& coordinator, const Ticket& ticket, const Seed& seed,
               std::uint32_t index, bool admit, Observation& observation,
               const Checkpoint& action = {},
               const std::function<void()>& on_admission = {}) {
    const auto expected_shape = ticket.job->shape;
    const auto checkpoint = [&](Stage stage, const Ticket& observed) {
        require(observed.job == ticket.job && observed.generation == ticket.generation,
                "checkpoint changed the published job identity");
        require(observed.attempt && observed.attempt->root_seed == seed &&
                observed.attempt->index == index, "checkpoint changed the attempt identity");
        if (stage == Stage::before_prepare) ++observation.before_prepare;
        if (stage == Stage::after_prepare) ++observation.after_prepare;
        if (stage == Stage::after_compute) ++observation.after_compute;
        if (stage == Stage::before_compute) {
            ++observation.before_compute;
            observation.bound = observed;
        }
        if (action) action(stage, observed);
    };
    const auto allow_launch = [&]() {
        ++observation.admissions;
        require(observation.before_compute == 1 && observation.admissions == 1,
                "compute admission was not single-shot");
        require(observation.bound.attempt && observation.bound.attempt->index == index,
                "admission lost the attempt index");
        require(coordinator.current(observation.bound), "admission accepted a stale ticket");
        if (on_admission) on_admission();
        return admit;
    };
    const auto compute = [&](const fullk::Input& input) {
        ++observation.computes;
        require(observation.computes == 1 && observation.admissions == 1 && admit,
                "compute ran without exactly one successful admission");
        require(observation.bound.job == ticket.job &&
                observation.bound.generation == ticket.generation &&
                observation.bound.attempt && observation.bound.attempt->root_seed == seed &&
                observation.bound.attempt->index == index,
                "compute lost the sealed job or attempt identity");
        require(coordinator.current(observation.bound), "compute ran for a stale ticket");
        require(input.shape.rows == expected_shape.rows && input.shape.cols == expected_shape.cols,
                "compute received another job shape");
        require(input.signal_attempt == index, "compute received another attempt index");
        require(input.device_fuse_a && input.device_jackpot && input.signal_stamp &&
                input.bt_resident_stamp, "compute did not receive the deferred device input");
        check_input(input, seed, index);
        fullk::Result result;
        result.jackpot_evaluated = true;
        result.jackpot_hit = false;
        return result;
    };
    return coordinator.run_attempt(ticket, seed, index, compute, checkpoint, true, allow_launch);
}

void verify(const std::string& label, const Ticket& ticket, const Seed& seed,
            std::uint32_t index, Status expected, int checkpoints, int admissions,
            const Observation& observation, const Result& result) {
    require(result.status == expected,
            label + ": expected " + status_name(expected) + ", got " +
            status_name(result.status) + ": " + result.error);
    require(result.ticket.job == ticket.job && result.ticket.generation == ticket.generation,
            label + ": result changed the published job identity");
    require(result.ticket.attempt && result.ticket.attempt->root_seed == seed &&
            result.ticket.attempt->index == index, label + ": result changed the attempt identity");
    require(result.error.empty() && !result.share, label + ": unexpected error or share");
    const int computes = expected == Status::miss ? 1 : 0;
    require(observation.before_prepare == 1 && observation.after_prepare == 1,
            label + ": preparation checkpoint count differs");
    require(observation.after_compute == computes, label + ": completion checkpoint count differs");
    require(observation.before_compute == checkpoints && observation.admissions == admissions,
            label + ": admission checkpoint count differs");
    require(observation.computes == computes, label + ": compute call count differs");
    if (expected == Status::cancelled) {
        require(computes == 0 && result.tiles_scanned == 0,
                label + ": cancellation was counted as a computed miss");
        ++cancelled;
    } else {
        const std::size_t tiles = ticket.job->shape.cols == 5120 ? 61440 : 72192;
        require(expected == Status::miss && result.tiles_scanned == tiles,
                label + ": computed miss has the wrong tile count");
        ++computed;
    }
    std::ostringstream out;
    out << "{\"case\":\"" << label << "\",\"shape\":[" << ticket.job->shape.rows << ','
        << ticket.job->shape.cols << "],\"generation\":" << result.ticket.generation
        << ",\"index\":" << index << ",\"status\":\"" << status_name(result.status)
        << "\",\"before_compute\":" << observation.before_compute
        << ",\"admissions\":" << observation.admissions << ",\"computes\":"
        << observation.computes << ",\"tiles_scanned\":" << result.tiles_scanned << '}';
    records.push_back(out.str());
}

// A stale job or a reused index must fail before binding an attempt. Do not
// include these probes in the count of prepared attempts.
void reject_claim(Coordinator& coordinator, const Ticket& ticket, Status expected) {
    int callbacks = 0;
    const auto result = coordinator.run_attempt(ticket, pearl_golden::fixed_seed, 0,
        [&](const fullk::Input&) { ++callbacks; return fullk::Result{}; },
        [&](Stage, const Ticket&) { ++callbacks; }, true, [&] { ++callbacks; return false; });
    require(callbacks == 0 && result.status == expected && !result.ticket.attempt &&
            result.ticket.job == ticket.job && result.ticket.generation == ticket.generation &&
            !result.share && result.tiles_scanned == 0, "rejected claim reached a callback or changed identity");
    require(result.error.empty() == (expected == Status::cancelled), "wrong claim error disposition");
    if (expected == Status::error)
        require(result.error.find("single-use") != std::string::npos, "wrong rejection reason");
    ++rejected;
}

enum class SwitchPoint { prepared, before_compute, admission };

void switching(int first_cols, int second_cols, SwitchPoint point) {
    const bool late = point == SwitchPoint::admission;
    const auto when = late ? "admission" :
        point == SwitchPoint::prepared ? "prepared" : "before-compute";
    const auto direction = std::to_string(first_cols) + "-" + std::to_string(second_cols) + "-" + when;
    const auto first = make_job(first_cols);
    const auto second = make_job(second_cols);
    const auto& seed = pearl_golden::fixed_seed;
    Coordinator coordinator;
    const auto initial = coordinator.publish(first);
    Ticket replacement;
    int changes = 0;
    const auto replace = [&] {
        ++changes;
        replacement = coordinator.publish(second);
    };
    Observation cancelled_observation;
    const auto old = execute(coordinator, initial, seed, 0, true, cancelled_observation,
        [&](Stage stage, const Ticket&) {
            if ((point == SwitchPoint::prepared && stage == Stage::after_prepare) ||
                (point == SwitchPoint::before_compute && stage == Stage::before_compute)) replace();
        }, [&] { if (late) replace(); });
    // Coordinator can absorb checkpoint errors on a retired job. Check effects here.
    require(changes == 1 && replacement.generation > initial.generation &&
            coordinator.cancelled(initial) && coordinator.current(replacement) &&
            initial.job->shape.cols == first_cols && replacement.job->shape.cols == second_cols &&
            initial.job->shape.rows == 1536 && replacement.job->shape.rows == 1536,
            direction + ": replacement did not retire the first ticket");
    verify("switch-" + direction + "-replace", initial, seed, 0, Status::cancelled,
           point != SwitchPoint::prepared, late, cancelled_observation, old);

    const auto second_live = coordinator.publish(second);
    require(second_live.generation == replacement.generation && second_live.job == replacement.job,
            direction + ": duplicate replacement reset its attempt plan");
    Observation second_observation;
    auto second_seed = seed;
    second_seed.back() ^= 1;
    const auto second_result = execute(coordinator, second_live, second_seed, 0, true, second_observation);
    verify("switch-" + direction + "-second", second_live, second_seed, 0, Status::miss, 1, 1,
           second_observation, second_result);

    const auto returned = coordinator.publish(first);
    require(returned.generation > second_live.generation && coordinator.cancelled(second_live),
            direction + ": return did not retire the second ticket");
    require(returned.job != initial.job && returned.job->shape.rows == 1536 &&
            returned.job->shape.cols == first_cols && coordinator.cancelled(initial) &&
            coordinator.current(returned), direction + ": old generation revived on return");
    reject_claim(coordinator, initial, Status::cancelled);
    Observation returned_observation;
    const auto returned_result = execute(coordinator, returned, seed, 0, true, returned_observation);
    verify("switch-" + direction + "-return", returned, seed, 0, Status::miss, 1, 1,
           returned_observation, returned_result);
    require(cancelled_observation.computes == 0 && second_observation.computes == 1,
            direction + ": later work ran the retired first job or repeated the second");
}

void invalidation(int cols) {
    const auto label = "invalidate-" + std::to_string(cols);
    const auto job = make_job(cols);
    const auto& seed = pearl_golden::fixed_seed;
    Coordinator coordinator;
    const auto original = coordinator.publish(job);
    Observation cancelled_observation;
    const auto old = execute(coordinator, original, seed, 0, true, cancelled_observation,
        [&](Stage stage, const Ticket&) {
            if (stage != Stage::after_prepare) return;
            require(coordinator.current(original), label + ": job was stale before invalidation");
            coordinator.invalidate();
        });
    require(coordinator.cancelled(original), label + ": invalidate retained the old ticket");
    verify(label + "-cancel", original, seed, 0, Status::cancelled, 0, 0, cancelled_observation, old);

    const auto next = coordinator.publish(job);
    require(next.generation > original.generation && next.job != original.job && coordinator.current(next),
            label + ": next job did not get a fresh generation");
    Observation next_observation;
    const auto next_result = execute(coordinator, next, seed, 0, true, next_observation);
    verify(label + "-next", next, seed, 0, Status::miss, 1, 1, next_observation, next_result);
}

void admission_refusal(int cols) {
    const auto label = "admission-" + std::to_string(cols);
    const auto job = make_job(cols);
    const auto& seed = pearl_golden::fixed_seed;
    Coordinator coordinator;
    const auto initial = coordinator.publish(job);
    Observation refused_observation;
    const auto refused = execute(coordinator, initial, seed, 0, false, refused_observation);
    verify(label + "-refused", initial, seed, 0, Status::cancelled, 1, 1, refused_observation, refused);
    require(coordinator.current(initial), label + ": refusal unexpectedly invalidated the job");

    const auto retry = coordinator.publish(job);
    require(retry.generation == initial.generation && retry.job == initial.job,
            label + ": duplicate notify reset the consumed attempt prefix");
    reject_claim(coordinator, retry, Status::error);
    Observation retry_observation;
    const auto permitted = execute(coordinator, retry, seed, 1, true, retry_observation);
    verify(label + "-permitted", retry, seed, 1, Status::miss, 1, 1, retry_observation, permitted);
}

void control(int cols) {
    const auto job = make_job(cols);
    const auto& seed = pearl_golden::fixed_seed;
    Coordinator coordinator;
    const auto ticket = coordinator.publish(job);
    Observation observation;
    const auto result = execute(coordinator, ticket, seed, 0, true, observation);
    verify("control-" + std::to_string(cols), ticket, seed, 0, Status::miss, 1, 1, observation, result);
}

} // namespace

int main() {
    try {
        require(pearl_golden::fixtures.back().cert_version == 3, "fixture is not synthetic v3");
        for (auto point : {SwitchPoint::prepared, SwitchPoint::before_compute, SwitchPoint::admission}) {
            switching(5120, 6016, point);
            switching(6016, 5120, point);
        }
        invalidation(5120);
        invalidation(6016);
        admission_refusal(5120);
        admission_refusal(6016);
        control(5120);
        control(6016);
        require(records.size() == 28 && computed == 18 && cancelled == 10 && rejected == 8,
                "scenario totals differ from the accepted matrix");
        std::cout << "{\"schema\":\"neuro.geo1_switch.v1\",\"status\":\"pass\",\"checks\":"
                  << checks << ",\"attempts\":" << records.size() << ",\"computed_misses\":"
                  << computed << ",\"cancelled_without_compute\":" << cancelled
                  << ",\"rejected_before_prepare\":" << rejected << ",\"cases\":[";
        for (std::size_t i = 0; i < records.size(); ++i) {
            if (i) std::cout << ',';
            std::cout << records[i];
        }
        std::cout << "]}\n";
        return 0;
    } catch (const std::exception& error) {
        std::cerr << "geo1_switch: " << error.what() << '\n';
        return 1;
    }
}
