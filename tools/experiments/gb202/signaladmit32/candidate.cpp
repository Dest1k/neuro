// SPDX-License-Identifier: MIT
// Exercise actual Coordinator::run_attempt denial at a reserved series boundary.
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
using neuro::host::Result;
using neuro::host::Seed;
using neuro::host::Stage;
using neuro::host::Status;
using neuro::host::Ticket;

std::size_t checks = 0;
void require(bool condition, const std::string& message) {
    if (!condition) throw std::runtime_error(message);
    ++checks;
}

Job make_job() {
    Job job;
    job.job_id = "signaladmit32";
    job.header = neuro::pearl_golden::fixed_header;
    job.target.fill(0);
    job.cert_version = 3;
    job.shape = {128, 128};
    job.connection = 7;
    return job;
}

AttemptOutcome outcome_of(Status status) {
    if (status == Status::found) return AttemptOutcome::found;
    if (status == Status::miss) return AttemptOutcome::miss;
    if (status == Status::cancelled) return AttemptOutcome::cancelled;
    return AttemptOutcome::error;
}

struct Forecast {
    Ticket ticket;
    MinerPlan plan;
    bool matches(const Ticket& other_ticket, const MinerPlan& other_plan) const {
        return !ticket.attempt && !other_ticket.attempt && ticket.generation == other_ticket.generation &&
               ticket.job == other_ticket.job && plan.series == other_plan.series &&
               plan.seed == other_plan.seed && plan.index == other_plan.index;
    }
};

struct Boundary {
    Ticket ticket;
    MinerPlan plan;
    Forecast forecast;
};

Boundary boundary(Coordinator& coordinator, MinerLedger& ledger, const Job& job) {
    auto ticket = coordinator.publish(job);
    const auto first = ledger.claim(job, false, false);
    for (std::uint32_t index = 0; index < neuro::pearl::max_attempts; ++index) {
        ledger.reserve_attempt(first.series, index);
        ledger.finish(first.series, index, AttemptOutcome::miss);
    }
    coordinator.restore_progress(ticket, first.seed, neuro::pearl::max_attempts);
    const auto plan = ledger.claim(job, false, false);
    require(plan.index == 0 && plan.series == first.series + 1, "next series did not start at index zero");
    const auto generation = ticket.generation;
    coordinator.open_series(ticket);
    require(coordinator.current(ticket) && ticket.generation == generation, "open_series changed Ticket generation");
    ledger.reserve_attempt(plan.series, plan.index);
    return Boundary{ticket, plan, Forecast{ticket, plan}};
}

// Observe the real Coordinator. Admission is short-circuited if its compute
// lease is unavailable, so cancelled alone does not establish a callback.
Result observe(Coordinator& coordinator, const Ticket& ticket, const MinerPlan& plan,
               const Compute& compute, const std::function<bool()>& allow, bool expect_miss) {
    std::vector<Stage> stages;
    std::size_t admissions = 0;
    bool at_boundary = false;
    const std::vector<Stage> prefix{Stage::before_prepare, Stage::after_prepare, Stage::before_compute};
    const auto result = coordinator.run_attempt(
        ticket, plan.seed, plan.index, compute,
        [&](Stage stage, const Ticket&) { stages.push_back(stage); }, false,
        [&] {
            ++admissions;
            at_boundary = stages == prefix && coordinator.current(ticket);
            return allow();
        });
    require(admissions == 1 && at_boundary, "expected one admission after preparation");
    auto expected = prefix;
    if (expect_miss) expected.push_back(Stage::after_compute);
    require(stages == expected, "unexpected checkpoint sequence");
    const auto& sealed = result.ticket;
    require(sealed.job == ticket.job && sealed.generation == ticket.generation && sealed.attempt &&
            sealed.attempt->root_seed == plan.seed && sealed.attempt->index == plan.index,
            "result is not bound to the original reserved attempt");
    require(result.tiles_scanned == (expect_miss ? 128u : 0u), "unexpected scan count");
    return result;
}

template<class Action>
void expect_rejection(MinerLedger& ledger, Action action, const std::string& reason) {
    try {
        action();
    } catch (const std::runtime_error& error) {
        require(error.what() == reason && ledger.healthy(), "unexpected failure or poisoned ledger");
        return;
    }
    throw std::runtime_error("missing rejection: " + reason);
}

void finish_once(MinerLedger& ledger, const MinerPlan& plan, AttemptOutcome outcome) {
    ledger.finish(plan.series, plan.index, outcome);
    // reserve_attempt already advanced the prefix. Verify settlement independently.
    expect_rejection(ledger, [&] { ledger.finish(plan.series, plan.index, outcome); },
                     "miner ledger: invalid attempt completion transition");
}

MinerPlan settle_and_require_next(MinerLedger& ledger, const Job& job, const MinerPlan& plan,
                                  const Result& result) {
    finish_once(ledger, plan, outcome_of(result.status));
    const auto next = ledger.claim(job, false, false);
    require(next.series == plan.series && next.seed == plan.seed && next.index == 1,
            "settled boundary did not advance to index one");
    expect_rejection(ledger, [&] { ledger.reserve_attempt(plan.series, 0); },
                     "miner ledger: attempt is already consumed, skipped or exhausted");
    return next;
}

void require_no_share(Coordinator& coordinator, const Result& result, int& commit_calls) {
    require(!result.share, "denied result contains a share");
    require(!coordinator.commit(result, [&](const neuro::host::Share&) { ++commit_calls; return true; }),
            "denied result was committed");
    require(commit_calls == 0, "denied result reached the share sink");
}

void require_miss_continuation(Coordinator& coordinator, MinerLedger& ledger, const Job& job,
                               const Ticket& ticket, const MinerPlan& next, const Compute& compute,
                               int& compute_calls, int expected_calls, int& commit_calls) {
    ledger.reserve_attempt(next.series, next.index);
    const Forecast continuation{ticket, next};
    auto allow = [&] { return coordinator.current(ticket) && continuation.matches(ticket, next); };
    auto result = observe(coordinator, ticket, next, compute, allow, true);
    require(result.status == Status::miss && result.error.empty() && next.index == 1,
            "index one continuation did not produce a real miss");
    require(compute_calls == expected_calls, "unexpected real Compute callback count");
    require_no_share(coordinator, result, commit_calls);
    finish_once(ledger, next, AttemptOutcome::miss);
    const auto after = ledger.claim(job, false, false);
    require(after.series == next.series && after.seed == next.seed && after.index == 2,
            "successful continuation did not settle index one");
}

} // namespace

int main(int argc, char** argv) {
    if (argc != 2) return 2;
    const auto root = fs::path(argv[1]) /
        ("run-" + std::to_string(std::chrono::steady_clock::now().time_since_epoch().count()) +
         "-" + std::to_string(::getpid()));
    fs::create_directories(root);
    const auto job = make_job();
    int compute_calls = 0, commit_calls = 0;
    const Compute compute = [&](const neuro::fullk::Input& input) {
        ++compute_calls;
        return neuro::fullk::reference(input);
    };

    Coordinator deny_coordinator;
    MinerLedger deny_ledger(root / "deny.ledger", "signaladmit32-deny");
    auto deny = boundary(deny_coordinator, deny_ledger, job);
    auto denied = observe(deny_coordinator, deny.ticket, deny.plan, compute, [] { return false; }, false);
    require(denied.status == Status::cancelled && denied.error.empty() && compute_calls == 0,
            "allow_launch=false did not cancel before Compute");
    require(deny_coordinator.current(deny.ticket) && deny.forecast.matches(deny.ticket, deny.plan),
            "same-job denial unexpectedly invalidated the Ticket");
    require_no_share(deny_coordinator, denied, commit_calls);
    auto next = settle_and_require_next(deny_ledger, job, deny.plan, denied);
    require(!deny.forecast.matches(deny.ticket, next), "forecast survived a change of index");
    require_miss_continuation(deny_coordinator, deny_ledger, job, deny.ticket, next,
                              compute, compute_calls, 1, commit_calls);

    Coordinator disconnect_coordinator;
    MinerLedger disconnect_ledger(root / "disconnect.ledger", "signaladmit32-disconnect");
    auto disconnect = boundary(disconnect_coordinator, disconnect_ledger, job);
    Ticket reissued;
    bool disconnected = false;
    const int disconnect_compute_before = compute_calls;
    auto cancelled = observe(
        disconnect_coordinator, disconnect.ticket, disconnect.plan, compute,
        [&] {
            disconnected = disconnect_coordinator.disconnect(job.connection);
            reissued = disconnect_coordinator.publish(job);
            return true;
        }, false);
    require(disconnected && reissued.job && reissued.generation != disconnect.ticket.generation,
            "allow_launch did not replace the actual Ticket");
    require(cancelled.status == Status::cancelled && cancelled.error.empty() &&
            compute_calls == disconnect_compute_before,
            "returning true after reissue bypassed the old-Ticket cancellation");
    require(!disconnect_coordinator.current(disconnect.ticket) &&
            disconnect_coordinator.current(reissued) && reissued.job != disconnect.ticket.job,
            "ticket replacement did not invalidate the old identity");
    require(!disconnect.forecast.matches(reissued, disconnect.plan),
            "old forecast survived the new Ticket generation");
    require_no_share(disconnect_coordinator, cancelled, commit_calls);
    next = settle_and_require_next(disconnect_ledger, job, disconnect.plan, cancelled);
    disconnect_coordinator.restore_progress(reissued, next.seed, next.index);
    const Forecast rebound{reissued, next};
    require(rebound.matches(reissued, next) && !disconnect.forecast.matches(reissued, next),
            "forecast was not rebound to actual restored prefix");
    require_miss_continuation(disconnect_coordinator, disconnect_ledger, job, reissued, next,
                              compute, compute_calls, 2, commit_calls);

    Coordinator error_coordinator;
    MinerLedger error_ledger(root / "error.ledger", "signaladmit32-error");
    auto error = boundary(error_coordinator, error_ledger, job);
    const int error_compute_before = compute_calls;
    auto failed = observe(
        error_coordinator, error.ticket, error.plan, compute,
        []() -> bool { throw std::runtime_error("synthetic admission failure"); }, false);
    require(failed.status == Status::error && compute_calls == error_compute_before &&
            failed.error.find("launch admission failed: synthetic admission failure") != std::string::npos,
            "allow_launch exception did not become an admission error");
    require_no_share(error_coordinator, failed, commit_calls);
    next = settle_and_require_next(error_ledger, job, error.plan, failed);
    require(next.index == 1 && compute_calls == 2,
            "error outcome unexpectedly released compute or index zero");
    std::cout << "PASS " << checks << " signaladmit32 checks; cancelled continuations=2; "
              << "error continuation=not attempted; compute=" << compute_calls << "\n";
}
