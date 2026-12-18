// SPDX-License-Identifier: MIT
#include "neuro/mining_job.hpp"
#include "fixtures/pearl_golden.hpp"

#include <cstdint>
#include <iostream>
#include <sstream>
#include <stdexcept>
#include <string>
#include <vector>

namespace {
using namespace neuro;
using namespace neuro::host;

constexpr std::uint32_t package_size = 4;
std::size_t checks = 0;
int handoffs = 0;
int next_probes = 0;
int repeat_guards = 0;
std::vector<std::string> records;

void require(bool condition, const std::string& message) {
    if (!condition) throw std::runtime_error(message);
    ++checks;
}

struct ReadyFailure final : std::runtime_error {
    ReadyFailure() : std::runtime_error("injected ready failure") {}
};

// Expected grid sizes are independent of the coordinator's tile_count().
std::size_t tiles_for(int cols) {
    if (cols == 5120) return 61440;
    if (cols == 6016) return 72192;
    throw std::invalid_argument("unexpected test shape");
}

Job make_job(int cols) {
    const auto& fixture = pearl_golden::fixtures.back();
    Job job;
    job.job_id = "offline-geo1-ready-v3";
    job.header = fixture.header;
    job.target[2] = 0x08;
    job.cert_version = fixture.cert_version;
    job.shape = {1536, cols};
    job.connection = 1;
    return job;
}

fullk::Result synthetic_miss() {
    fullk::Result result;
    result.jackpot_evaluated = true;
    result.jackpot_hit = false;
    return result;
}

void no_handoff(Coordinator& coordinator, const Result& result, const std::string& label) {
    require(!result.share, label + ": result contained a share");
    require(!coordinator.commit(result, [&](const Share&) { ++handoffs; return true; }),
            label + ": result reached the handoff sink");
}

void check_identity(const Ticket& observed, const Ticket& ticket, std::uint32_t index,
                    const std::string& label) {
    require(observed.job == ticket.job && observed.generation == ticket.generation,
            label + ": job or generation changed");
    require(observed.attempt && observed.attempt->root_seed == pearl_golden::fixed_seed &&
            observed.attempt->index == index, label + ": attempt identity changed");
}

void reject_repeat(Coordinator& coordinator, const Ticket& ticket, std::uint32_t first, bool current,
                   const std::string& label) {
    int scan_calls = 0;
    int replay_calls = 0;
    int ready_calls = 0;
    const auto repeated = coordinator.run_batch(ticket, pearl_golden::fixed_seed, first, package_size,
        [&](std::uint32_t count, const NextPanel&) {
            ++scan_calls;
            return std::vector<int>(count, -1);
        }, [&](const fullk::Input&) {
            ++replay_calls;
            return synthetic_miss();
        }, [] { return true; }, [&](const Result&) { ++ready_calls; });
    require(repeated.size() == package_size && scan_calls == 0 && replay_calls == 0 && ready_calls == 0,
            label + ": repeated prefix reached scan, replay or ready");
    for (std::size_t i = 0; i < repeated.size(); ++i) {
        const auto& result = repeated[i];
        require(result.ticket.job == ticket.job && result.ticket.generation == ticket.generation &&
                !result.ticket.attempt && result.tiles_scanned == 0,
                label + ": repeated prefix changed ticket, reserved work or credited tiles");
        if (current && i == 0) {
            require(result.status == Status::error &&
                    result.error.find("consecutive") != std::string::npos,
                    label + ": current repeated prefix was not rejected as consumed");
        } else {
            require(result.status == Status::cancelled && result.error.empty(),
                    label + ": repeated prefix produced an unexpected status");
        }
        no_handoff(coordinator, result, label + ": repeated result");
    }
    ++repeat_guards;
}

void check_next(Coordinator& coordinator, const Ticket& ticket, std::uint32_t index,
                const std::string& label) {
    int admissions = 0;
    int computes = 0;
    Ticket bound;
    const auto next = coordinator.run_attempt(ticket, pearl_golden::fixed_seed, index,
        [&](const fullk::Input& input) {
            ++computes;
            check_identity(bound, ticket, index, label + ": before next compute");
            require(coordinator.current(bound),
                    label + ": next attempt lost its current ticket");
            require(input.shape.rows == ticket.job->shape.rows &&
                    input.shape.cols == ticket.job->shape.cols && input.signal_attempt == index,
                    label + ": next attempt received the wrong shape or index");
            return synthetic_miss();
        }, [&](Stage stage, const Ticket& observed) {
            if (stage == Stage::before_compute) bound = observed;
        }, true, [&] {
            ++admissions;
            return true;
        });
    check_identity(next.ticket, ticket, index, label + ": next result");
    require(next.status == Status::miss && next.error.empty() &&
            next.tiles_scanned == tiles_for(ticket.job->shape.cols),
            label + ": next permissible index failed: " + next.error);
    require(admissions == 1 && computes == 1,
            label + ": next permissible index had the wrong call counts");
    no_handoff(coordinator, next, label + ": next result");
    ++next_probes;
}

struct Totals {
    int simulated = 0;
    int entered = 0;
    int returned = 0;
    int normal = 0;
    int exceptions = 0;
    int misses = 0;
    int cancelled = 0;
    int errors = 0;
    std::size_t tiles = 0;
};

Totals totals;

void run_case(int from_cols, int to_cols, int boundary, const std::string& kind,
              std::uint32_t first = 0) {
    const bool replace = kind == "replace" || kind == "replace_throw";
    const bool throws = kind == "throw" || kind == "replace_throw";
    const bool invalid_last = kind == "invalid_last";
    const auto label = kind + "-" + std::to_string(from_cols) + "-" +
                       std::to_string(to_cols) + "-r" + std::to_string(boundary) +
                       (first ? "-first" + std::to_string(first) : "");
    Coordinator coordinator;
    const auto ticket = coordinator.publish(make_job(from_cols));
    require(ticket.job && ticket.job->shape.rows == 1536 && ticket.job->shape.cols == from_cols,
            label + ": initial shape differs");
    if (first) coordinator.restore_progress(ticket, pearl_golden::fixed_seed, first);
    Ticket replacement;
    std::vector<Result> entered;
    std::vector<std::uint32_t> returned;
    int simulated = 0;
    int scans = 0;
    int replay_calls = 0;
    const auto scan = [&](std::uint32_t count, const NextPanel& next) {
        ++scans;
        require(count == package_size, label + ": unexpected scan size");
        std::vector<int> hits;
        for (std::uint32_t i = 0; i < count; ++i) {
            const auto* panel = next();
            require(panel && panel->shape.rows == 1536 && panel->shape.cols == from_cols &&
                    panel->signal_attempt == first + i,
                    label + ": full scan received the wrong panel");
            ++simulated;
            hits.push_back(-1);
        }
        if (invalid_last) hits.back() = static_cast<int>(tiles_for(from_cols));
        return hits;
    };
    const auto ready = [&](const Result& result) {
        const auto index = first + static_cast<std::uint32_t>(entered.size());
        // Count entry before checking the value, even if a nested failure is swallowed.
        entered.push_back(result);
        require(simulated == 4 && coordinator.current(ticket), label + ": premature or stale ready");
        check_identity(result.ticket, ticket, index, label + ": ready entry");
        require(result.status == Status::miss && result.error.empty() &&
                result.tiles_scanned == tiles_for(from_cols), label + ": invalid ready miss");
        if (replace && static_cast<int>(entered.size()) == boundary) {
            replacement = coordinator.publish(make_job(to_cols));
            require(replacement.job && replacement.job != ticket.job &&
                    replacement.generation > ticket.generation && replacement.job->shape.rows == 1536 &&
                    replacement.job->shape.cols == to_cols && coordinator.cancelled(ticket) &&
                    coordinator.current(replacement),
                    label + ": ready replacement did not retire the old generation");
        }
        if (throws && static_cast<int>(entered.size()) == boundary) throw ReadyFailure{};
        returned.push_back(index);
    };

    std::vector<Result> results;
    bool external_return = false;
    std::string external_error;
    try {
        results = coordinator.run_batch(ticket, pearl_golden::fixed_seed, first, package_size,
                                        scan, [&](const fullk::Input&) {
                                            ++replay_calls;
                                            return synthetic_miss();
                                        }, [] { return true; }, ready);
        external_return = true;
    } catch (const ReadyFailure& error) {
        external_error = error.what();
    }

    const int expected_entries = invalid_last ? 0 : boundary;
    const int expected_returns = throws ? boundary - 1 : expected_entries;
    require(scans == 1 && simulated == 4 && replay_calls == 0,
            label + ": scenario did not fully scan exactly four panels without replay");
    require(static_cast<int>(entered.size()) == expected_entries &&
            static_cast<int>(returned.size()) == expected_returns,
            label + ": ready entry or successful callback return count differs");
    for (std::size_t i = 0; i < returned.size(); ++i)
        require(returned[i] == first + i, label + ": ready returned twice or out of order");
    for (const auto& result : entered) no_handoff(coordinator, result, label + ": ready observation");

    int result_misses = 0;
    int result_cancelled = 0;
    int result_errors = 0;
    std::size_t result_tiles = 0;
    if (throws) {
        require(!external_return && external_error == "injected ready failure" && results.empty(),
                label + ": ready exception did not escape to the external caller");
        require(entered.size() == returned.size() + 1,
                label + ": throwing callback was incorrectly counted as returned");
    } else {
        require(external_return && external_error.empty() && results.size() == package_size,
                label + ": run_batch did not complete normally: " + external_error);
        for (std::size_t i = 0; i < results.size(); ++i) {
            const auto& result = results[i];
            const auto item = label + ": returned result " + std::to_string(i);
            check_identity(result.ticket, ticket, first + i, item);
            if (invalid_last && i == 0) {
                require(result.status == Status::error && result.tiles_scanned == 0 &&
                        result.error == "batch tile outside grid", item + ": missing scan error");
                ++result_errors;
            } else if (static_cast<int>(i) < expected_entries) {
                require(result.status == Status::miss && result.error.empty() &&
                        result.tiles_scanned == tiles_for(from_cols),
                        item + " did not retain its computed miss");
                ++result_misses;
                result_tiles += result.tiles_scanned;
            } else {
                require(result.status == Status::cancelled && result.error.empty() &&
                        result.tiles_scanned == 0,
                        item + ": unpublished tail was not cancelled");
                ++result_cancelled;
            }
            no_handoff(coordinator, result, item);
        }
    }

    std::uint32_t next_index = first + package_size;
    if (replace) {
        require(replacement.job && coordinator.cancelled(ticket) && coordinator.current(replacement),
                label + ": replacement ticket is not current");
        reject_repeat(coordinator, ticket, first, false, label + "-old-repeat");
        next_index = 0;
        check_next(coordinator, replacement, next_index, label + "-new-next");
    } else {
        require(coordinator.current(ticket), label + ": current generation changed unexpectedly");
        reject_repeat(coordinator, ticket, first, true, label + "-current-repeat");
        check_next(coordinator, ticket, next_index, label + "-current-next");
    }

    totals.simulated += simulated;
    totals.entered += static_cast<int>(entered.size());
    totals.returned += static_cast<int>(returned.size());
    if (external_return) ++totals.normal;
    else ++totals.exceptions;
    totals.misses += result_misses;
    totals.cancelled += result_cancelled;
    totals.errors += result_errors;
    totals.tiles += result_tiles;
    std::ostringstream out;
    out << "{\"case\":\"" << label << "\",\"from\":" << from_cols << ",\"to\":" << to_cols
        << ",\"first\":" << first << ",\"boundary\":" << boundary << ",\"simulated\":" << simulated
        << ",\"ready_entered\":" << entered.size() << ",\"ready_returned\":" << returned.size()
        << ",\"completion\":\"" << (external_return ? "return" : "exception")
        << "\",\"external_error\":\"" << external_error << "\",\"results_returned\":"
        << (external_return ? "true" : "false");
    if (external_return)
        out << ",\"result_misses\":" << result_misses << ",\"result_cancelled\":" << result_cancelled
            << ",\"result_errors\":" << result_errors << ",\"result_tiles\":" << result_tiles;
    out << ",\"next_index\":" << next_index << '}';
    records.push_back(out.str());
}

} // namespace

int main() {
    try {
        require(pearl_golden::fixtures.back().cert_version == 3, "fixture is not synthetic v3");
        for (const int from_cols : {5120, 6016}) {
            const int to_cols = from_cols == 5120 ? 6016 : 5120;
            for (const int boundary : {1, 3}) run_case(from_cols, to_cols, boundary, "replace");
        }
        for (const int cols : {5120, 6016}) {
            for (const int boundary : {1, 3}) run_case(cols, cols, boundary, "throw");
        }
        for (const int cols : {5120, 6016}) run_case(cols, cols, 4, "control");

        require(records.size() == 10 && next_probes == 10 && repeat_guards == 10,
                "scenario, next probe or repeat guard totals differ");
        require(totals.simulated == 40 && totals.entered == 24 && totals.returned == 20 &&
                totals.normal == 6 && totals.exceptions == 4 && totals.misses == 16 &&
                totals.cancelled == 8 && totals.tiles == 1069056 && handoffs == 0,
                "aggregate ready accounting or zero-handoff contract differs");
        for (const int cols : {5120, 6016}) {
            const int other = cols == 5120 ? 6016 : 5120;
            for (const int boundary : {1, 3}) run_case(cols, other, boundary, "replace_throw", 4);
            run_case(cols, cols, 4, "control", 4);
            run_case(cols, cols, 0, "invalid_last", 4);
        }
        require(records.size() == 18 && next_probes == 18 && repeat_guards == 18,
                "extended scenario, next probe or repeat guard totals differ");
        require(totals.simulated == 72 && totals.entered == 40 && totals.returned == 32 &&
                totals.normal == 10 && totals.exceptions == 8 && totals.misses == 24 &&
                totals.cancelled == 14 && totals.errors == 2 && totals.tiles == 1603584 && handoffs == 0,
                "extended ready accounting or zero-handoff contract differs");
        std::cout << "{\"schema\":\"neuro.geo1_ready.v1\",\"status\":\"pass\",\"checks\":"
                  << checks << ",\"cases\":" << records.size() << ",\"simulated\":"
                  << totals.simulated << ",\"ready_entered\":" << totals.entered
                  << ",\"ready_returned\":" << totals.returned << ",\"normal_returns\":"
                  << totals.normal << ",\"exceptions\":" << totals.exceptions
                  << ",\"result_misses\":" << totals.misses << ",\"result_cancelled\":"
                  << totals.cancelled << ",\"result_errors\":" << totals.errors << ",\"result_tiles\":" << totals.tiles
                  << ",\"next_probes\":" << next_probes << ",\"repeat_guards\":" << repeat_guards
                  << ",\"handoffs\":" << handoffs << ",\"observations\":[";
        for (std::size_t i = 0; i < records.size(); ++i) {
            if (i) std::cout << ',';
            std::cout << records[i];
        }
        std::cout << "]}\n";
        return 0;
    } catch (const std::exception& error) {
        std::cerr << "geo1_ready: " << error.what() << '\n';
        return 1;
    }
}
