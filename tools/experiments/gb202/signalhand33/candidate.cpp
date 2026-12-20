// SPDX-License-Identifier: MIT
// Verify single-use prepared-input adoption inside a build-only Coordinator variant.
#include "neuro/miner_ledger.hpp"
#include "neuro/pearl_input.hpp"
#include "fixtures/pearl_golden.hpp"

#include <chrono>
#include <cstdint>
#include <filesystem>
#include <functional>
#include <iostream>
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
using neuro::host::Stage;
using neuro::host::Status;
using neuro::host::Ticket;

std::size_t checks = 0;
int prepare_calls = 0;
void require(bool condition, const std::string& message) {
    if (!condition) throw std::runtime_error(message);
    ++checks;
}

extern "C" neuro::pearl::PreparedInput __real__ZN5neuro5pearl14prepare_zero_bERKNS0_7RequestERKSt8functionIFvvEE(
    const neuro::pearl::Request&, const std::function<void()>&);
extern "C" neuro::pearl::PreparedInput __wrap__ZN5neuro5pearl14prepare_zero_bERKNS0_7RequestERKSt8functionIFvvEE(
    const neuro::pearl::Request& request, const std::function<void()>& control) {
    ++prepare_calls;
    return __real__ZN5neuro5pearl14prepare_zero_bERKNS0_7RequestERKSt8functionIFvvEE(request, control);
}

Job make_job() {
    Job job;
    job.job_id = "signalhand33";
    job.header = neuro::pearl_golden::fixed_header;
    job.target.fill(0);
    job.cert_version = 3;
    job.shape = {128, 128};
    job.connection = 7;
    return job;
}

MinerPlan make_prefix(const fs::path& path, const Job& job) {
    MinerLedger ledger(path, "signalhand33");
    const auto first = ledger.claim(job, false, false);
    for (std::uint32_t index = 0; index < neuro::pearl::max_attempts; ++index) {
        ledger.reserve_attempt(first.series, index);
        ledger.finish(first.series, index, AttemptOutcome::miss);
    }
    return first;
}

struct Boundary { Ticket ticket; MinerPlan plan; };
Boundary open_boundary(Coordinator& coordinator, MinerLedger& ledger, const Job& job,
                       const MinerPlan& first) {
    auto ticket = coordinator.publish(job);
    coordinator.restore_progress(ticket, first.seed, neuro::pearl::max_attempts);
    const auto plan = ledger.claim(job, false, false);
    require(plan.series == first.series + 1 && plan.seed != first.seed && plan.index == 0,
            "next series did not receive a fresh seed at index zero");
    const auto generation = ticket.generation;
    coordinator.open_series(ticket);
    require(coordinator.current(ticket) && ticket.generation == generation, "open_series changed generation");
    ledger.reserve_attempt(plan.series, plan.index);
    return {ticket, plan};
}

struct Observation {
    MinerPlan plan;
    neuro::fullk::Result arithmetic;
};

enum class Case {
    stock, forecast, denied, reissued, exception, empty, ordinary, stale,
    checkpoint_error, no_allow, replaced, series, seed, index, deferred, revoked
};

template<class Prepare>
void reject_prepare(Prepare call) {
    const auto before = prepare_calls;
    try {
        call();
    } catch (const std::invalid_argument&) {
        require(prepare_calls == before, "invalid forecast reached the adapter");
        return;
    }
    throw std::runtime_error("invalid forecast accepted");
}

void check_scope(const Job& job, const MinerPlan& plan) {
    Coordinator c;
    auto different = job;
    different.shape = {1536, 5120};
    const auto wrong = c.publish(different);
    reject_prepare([&] { c.prepare_forecast(wrong, plan); });
    const auto ticket = c.publish(job);
    reject_prepare([&] { c.prepare_forecast(wrong, plan); });
    reject_prepare([&] { c.prepare_forecast(ticket, plan, true); });
    auto changed = plan;
    ++changed.index;
    reject_prepare([&] { c.prepare_forecast(ticket, changed); });
    changed = plan;
    changed.series = 0;
    reject_prepare([&] { c.prepare_forecast(ticket, changed); });
    require(!c.forecast_pending(), "rejected input occupied the slot");
}

Observation exercise(Case mode, const fs::path& path, const Job& job, const MinerPlan& prefix) {
    Coordinator c;
    MinerLedger ledger(path, "signalhand33");
    const auto boundary = open_boundary(c, ledger, job, prefix);
    const auto& plan = boundary.plan;
    auto ticket = boundary.ticket;
    Observation out{plan, {}};
    const bool ordinary = mode == Case::stock || mode == Case::ordinary;
    const bool stage_input = mode != Case::stock && mode != Case::empty;
    const bool compute_expected = ordinary || mode == Case::forecast;
    const auto before = prepare_calls;
    if (stage_input) {
        c.prepare_forecast(ticket, plan);
        require(c.forecast_pending(), "missing prepared input");
        reject_prepare([&] { c.prepare_forecast(ticket, plan); });
    }
    require(prepare_calls - before == int(stage_input), "wrong initial preparation count");
    if (mode == Case::reissued || mode == Case::stale) {
        require(c.disconnect(job.connection) && !c.forecast_pending(), "stale slot retained");
        if (mode == Case::reissued) {
            ticket = c.publish(job);
            require(ticket.generation != boundary.ticket.generation && ticket.job != boundary.ticket.job,
                    "same job was not reissued");
        }
    }

    auto requested = plan;
    if (mode == Case::series) ++requested.series;
    if (mode == Case::seed) requested.seed[0] ^= 1;
    if (mode == Case::index) ++requested.index;
    std::vector<Stage> stages;
    const std::vector<Stage> prepared{Stage::before_prepare, Stage::after_prepare, Stage::before_compute};
    int admissions = 0, computes = 0;
    auto checkpoint = [&](Stage stage, const Ticket&) {
        stages.push_back(stage);
        if (stage != Stage::before_prepare) return;
        if (mode == Case::checkpoint_error) throw std::runtime_error("early checkpoint");
        if (mode == Case::replaced) c.invalidate();
    };
    std::function<bool()> permit = [&] {
        ++admissions;
        require(stages == prepared && c.current(ticket), "misplaced admission call");
        if (mode == Case::exception) throw std::runtime_error("forecast admission failure");
        if (mode == Case::revoked) c.invalidate();
        return mode != Case::denied;
    };
    if (mode == Case::no_allow) permit = {};
    const Compute compute = [&](const neuro::fullk::Input& input) {
        ++computes;
        require(admissions == 1 && stages == prepared && c.current(ticket), "unadmitted Compute");
        out.arithmetic = neuro::fullk::reference(input);
        return out.arithmetic;
    };
    const auto result = c.run_attempt(ticket, plan.seed, plan.index, compute, checkpoint,
                                      mode == Case::deferred, permit, ordinary ? nullptr : &requested);
    const bool expect_error = mode == Case::checkpoint_error || mode == Case::exception ||
                              mode == Case::no_allow;
    const bool reaches_gate = compute_expected || mode == Case::denied || mode == Case::revoked ||
                              mode == Case::exception;
    const auto status = compute_expected ? Status::miss : expect_error ? Status::error : Status::cancelled;
    require(result.status == status && !result.share, "unexpected status or share");
    require(result.error.empty() == !expect_error, "unexpected error state");
    if (mode == Case::exception)
        require(result.error == "launch admission failed: forecast admission failure", "masked admission error");
    if (mode == Case::checkpoint_error) require(result.error == "early checkpoint", "masked checkpoint error");
    if (mode == Case::no_allow)
        require(result.error == "forecast requires launch admission", "missing gate not reported");
    auto expected = reaches_gate ? prepared : std::vector<Stage>{Stage::before_prepare};
    if (mode == Case::stale) expected.clear();
    if (compute_expected) expected.push_back(Stage::after_compute);
    require(stages == expected, "wrong checkpoint order");
    require(admissions == int(reaches_gate) && computes == int(compute_expected), "wrong callback count");
    require(result.tiles_scanned == (compute_expected ? 128u : 0u), "unexpected scan count");
    require(prepare_calls - before == int(stage_input) + int(ordinary), "unexpected fallback to preparation");
    require(c.forecast_pending() == (mode == Case::ordinary), "wrong ownership after attempt");
    require(result.ticket.job == ticket.job && result.ticket.generation == ticket.generation,
            "result identifies another job");
    if (mode != Case::stale) {
        require(result.ticket.attempt && result.ticket.attempt->root_seed == plan.seed &&
                result.ticket.attempt->index == plan.index, "wrong sealed identity");
    }
    if (mode == Case::denied) {
        const auto repeat = c.run_attempt(ticket, plan.seed, plan.index, compute, {}, false, permit, &plan);
        require(repeat.status == Status::error && repeat.error == "attempt indices must be consecutive and single-use" &&
                prepare_calls == before + 1 && admissions == 1 && computes == 0, "denied attempt replayed");
    }
    const auto outcome = status == Status::miss ? AttemptOutcome::miss :
                         status == Status::error ? AttemptOutcome::error : AttemptOutcome::cancelled;
    ledger.finish(plan.series, plan.index, outcome);
    const auto next = ledger.claim(job);
    require(ledger.healthy() && next.series == plan.series && next.seed == plan.seed && next.index == 1,
            "reserved index zero was not consumed");
    if (mode == Case::ordinary) {
        c.invalidate();
        require(!c.forecast_pending(), "unclaimed slot survived invalidation");
    }
    return out;
}
} // namespace

int main(int argc, char** argv) {
    if (argc != 2) return 2;
    const auto root = fs::path(argv[1]) /
        ("run-" + std::to_string(std::chrono::steady_clock::now().time_since_epoch().count()) +
         "-" + std::to_string(::getpid()));
    fs::create_directories(root);
    const auto job = make_job();
    const auto prefix = make_prefix(root / "prefix.ledger", job);
    const auto run = [&](Case mode) {
        const auto path = root / (std::to_string(static_cast<int>(mode)) + ".ledger");
        fs::copy_file(root / "prefix.ledger", path);
        return exercise(mode, path, job, prefix);
    };
    const auto hand = run(Case::forecast);
    const auto stock = run(Case::stock);
    require(hand.plan.series == stock.plan.series && hand.plan.seed == stock.plan.seed &&
            hand.plan.index == stock.plan.index, "different ledger plans");
    require(!hand.arithmetic.transcript.empty() && !hand.arithmetic.final_c.empty() &&
            hand.arithmetic.transcript == stock.arithmetic.transcript &&
            hand.arithmetic.final_c == stock.arithmetic.final_c, "Compute differs from stock");
    check_scope(job, hand.plan);
    for (auto mode : {Case::denied, Case::reissued, Case::exception, Case::empty, Case::ordinary,
                      Case::stale, Case::checkpoint_error, Case::no_allow, Case::replaced,
                      Case::series, Case::seed, Case::index, Case::deferred, Case::revoked})
        run(mode);
    std::cout << "PASS " << checks << " signalhand33 checks, forecast prepare=1+0, stock prepare=0+1\n";
}
