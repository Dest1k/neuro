// SPDX-License-Identifier: MIT
#include "neuro/compute_suspend.hpp"
#include "neuro/mining_job.hpp"
#include "fixtures/pearl_golden.hpp"

#include <chrono>
#include <cstdint>
#include <future>
#include <iostream>
#include <sstream>
#include <stdexcept>
#include <string>
#include <thread>
#include <utility>
#include <vector>

namespace {
using namespace neuro;
using namespace neuro::host;
using namespace std::chrono_literals;

constexpr std::uint32_t package_size = 4;
std::size_t checks = 0;
int handoffs = 0;
int allowed_probes = 0;
int rejected_reuses = 0;
std::vector<std::string> records;

void require(bool condition, const std::string& message) {
    if (!condition) throw std::runtime_error(message);
    ++checks;
}

// Only the coordinator thread touches the fixture, counters and panel cache.
// The stopper must never wait for the lease from its own thread of execution.
class Hold {
public:
    void request() {
        require(!stopper_.valid(), "duplicate HOLD request");
        stopper_ = std::async(std::launch::async, [] { suspend_compute(false); });
        const auto deadline = std::chrono::steady_clock::now() + 10s;
        while (!compute_suspended()) {
            if (std::chrono::steady_clock::now() >= deadline)
                throw std::runtime_error("HOLD was not asserted before the deadline");
            std::this_thread::yield();
        }
        // Under HOLD only a thread already inside a lease can re-enter.
        ComputeLease nested(true);
        require(nested && stopper_.wait_for(0s) == std::future_status::timeout,
                "HOLD observed without an outstanding lease");
    }

    void finish() {
        require(stopper_.valid() && stopper_.wait_for(10s) == std::future_status::ready,
                "suspend_compute did not drain the open lease");
        stopper_.get();
        require(compute_suspended(), "HOLD did not remain asserted before resume");
    }

    ~Hold() {
        // On error the callback and its lease have unwound by this point.
        // CTest bounds the entire process, including this join.
        if (stopper_.valid()) stopper_.wait();
        if (compute_suspended()) resume_compute();
    }

private:
    std::future<void> stopper_;
};

std::size_t expected_tiles(int cols) {
    // Independent of the tile_count() used to populate the production result.
    if (cols == 5120) return 61440;
    if (cols == 6016) return 72192;
    throw std::runtime_error("unknown panel width");
}

bool matches(const Ticket& bound, const Ticket& job, std::uint32_t index) {
    return bound.job == job.job && bound.generation == job.generation &&
           bound.attempt && bound.attempt->root_seed == pearl_golden::fixed_seed &&
           bound.attempt->index == index;
}

Job make_job(int cols) {
    const auto& fixture = pearl_golden::fixtures.back();
    Job job;
    job.job_id = "offline-geo1-prefix-v3";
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

struct Summary {
    std::string label;
    std::string mode;
    std::string kind;
    int from_cols = 0;
    int to_cols = 0;
    int stop_after = 0;
    int requested = 0;
    int reserved = 0;
    int simulated = 0;
    int misses = 0;
    int ready = 0;
    int cancelled = 0;
    std::size_t tiles = 0;
    std::uint32_t next_index = 0;
};

struct Totals {
    int requested = 0;
    int reserved = 0;
    int simulated = 0;
    int misses = 0;
    int ready = 0;
    int cancelled = 0;
    std::size_t tiles = 0;
};

Totals totals;

Summary summarize(Coordinator& coordinator, const Ticket& ticket, const std::string& label,
                  const std::string& mode, const std::string& kind, int from_cols, int to_cols,
                  int stop_after, const std::vector<Result>& results, int simulated, int ready) {
    Summary summary;
    summary.label = label;
    summary.mode = mode;
    summary.kind = kind;
    summary.from_cols = from_cols;
    summary.to_cols = to_cols;
    summary.stop_after = stop_after;
    summary.requested = static_cast<int>(results.size());
    summary.simulated = simulated;
    summary.ready = ready;
    const auto requested = kind == "cutoff" ? static_cast<std::uint32_t>(stop_after) : package_size;
    const auto prefix = kind == "full" ? package_size :
                        kind == "replace" ? 0u : static_cast<std::uint32_t>(stop_after);
    require(results.size() == requested, label + ": requested count differs");
    for (std::size_t i = 0; i < results.size(); ++i) {
        const auto& result = results[i];
        const auto item = label + ": result " + std::to_string(i);
        require(matches(result.ticket, ticket, i), item + " changed job or attempt identity");
        ++summary.reserved;
        require(result.status == (i < prefix ? Status::miss : Status::cancelled),
                item + " has the wrong status for its position in the prefix");
        require(result.error.empty(), item + " produced an unexpected error: " + result.error);
        if (result.status == Status::miss) {
            ++summary.misses;
            summary.tiles += result.tiles_scanned;
            require(result.tiles_scanned == expected_tiles(from_cols),
                    item + " has the wrong miss tile count");
        } else {
            require(result.status == Status::cancelled && result.tiles_scanned == 0,
                    item + " credited tiles to a cancelled attempt");
            ++summary.cancelled;
        }
        no_handoff(coordinator, result, item);
    }
    return summary;
}

void check_next(Coordinator& coordinator, const Ticket& ticket, std::uint32_t next_index,
                int rejected_index, const std::string& label) {
    require(!compute_suspended(), label + ": next probe remained under HOLD");
    if (rejected_index >= 0) {
        int checkpoints = 0;
        int admissions = 0;
        int computes = 0;
        const auto rejected = coordinator.run_attempt(ticket, pearl_golden::fixed_seed,
            static_cast<std::uint32_t>(rejected_index),
            [&](const fullk::Input&) {
                ++computes;
                return synthetic_miss();
            }, [&](Stage, const Ticket&) { ++checkpoints; }, true, [&] {
                ++admissions;
                return true;
            });
        require(rejected.status == Status::error && rejected.tiles_scanned == 0 &&
                rejected.ticket.job == ticket.job && rejected.ticket.generation == ticket.generation &&
                !rejected.ticket.attempt &&
                rejected.error.find("consecutive") != std::string::npos,
                label + ": consumed index became reusable: " + rejected.error);
        require(checkpoints == 0 && admissions == 0 && computes == 0,
                label + ": rejected index reached preparation, admission or compute");
        no_handoff(coordinator, rejected, label + ": rejected index");
        ++rejected_reuses;
    }

    int admissions = 0;
    int computes = 0;
    Ticket bound;
    const auto next = coordinator.run_attempt(ticket, pearl_golden::fixed_seed, next_index,
        [&](const fullk::Input& input) {
            ++computes;
            require(matches(bound, ticket, next_index) && coordinator.current(bound),
                    label + ": next probe lost its current bound ticket");
            require(input.shape.rows == ticket.job->shape.rows &&
                    input.shape.cols == ticket.job->shape.cols && input.signal_attempt == next_index,
                    label + ": next probe received the wrong shape or index");
            return synthetic_miss();
        }, [&](Stage stage, const Ticket& observed) {
            if (stage == Stage::before_compute) bound = observed;
        }, true, [&] {
            ++admissions;
            return true;
        });
    require(next.status == Status::miss && next.error.empty() &&
            matches(next.ticket, ticket, next_index) &&
            next.tiles_scanned == expected_tiles(ticket.job->shape.cols),
            label + ": first permissible index did not produce exactly one miss: " + next.error);
    require(admissions == 1 && computes == 1,
            label + ": first permissible index had the wrong admission or compute count");
    no_handoff(coordinator, next, label + ": next probe");
    ++allowed_probes;
}

void record_summary(Summary summary) {
    const auto label = summary.label;
    const bool cutoff = summary.kind == "cutoff";
    const bool replaced = summary.kind == "replace";
    const int requested = cutoff ? summary.stop_after : static_cast<int>(package_size);
    const int simulated = summary.kind == "full" ? requested : summary.stop_after;
    const int credited = replaced ? 0 : simulated;
    require(summary.requested == requested && summary.reserved == requested &&
            summary.simulated == simulated && summary.misses == credited &&
            summary.ready == credited && summary.cancelled == requested - credited &&
            summary.tiles == credited * expected_tiles(summary.from_cols) &&
            summary.next_index == (replaced ? 0u : static_cast<std::uint32_t>(requested)),
            label + ": prefix accounting differs");
    totals.requested += summary.requested;
    totals.reserved += summary.reserved;
    totals.simulated += summary.simulated;
    totals.misses += summary.misses;
    totals.ready += summary.ready;
    totals.cancelled += summary.cancelled;
    totals.tiles += summary.tiles;
    std::ostringstream out;
    out << "{\"case\":\"" << label << "\",\"mode\":\"" << summary.mode
        << "\",\"kind\":\"" << summary.kind << "\",\"from\":" << summary.from_cols
        << ",\"to\":" << summary.to_cols << ",\"stop_after\":" << summary.stop_after
        << ",\"requested\":" << summary.requested << ",\"reserved\":" << summary.reserved
        << ",\"simulated\":" << summary.simulated << ",\"misses\":" << summary.misses
        << ",\"ready\":" << summary.ready << ",\"cancelled\":" << summary.cancelled
        << ",\"tiles\":" << summary.tiles << ",\"next_index\":" << summary.next_index << '}';
    records.push_back(out.str());
}

void run_batch_case(int from_cols, int to_cols, int stop_after, const std::string& kind) {
    const auto label = kind + "-B-" + std::to_string(from_cols) + "-" +
                       std::to_string(to_cols) + "-p" + std::to_string(stop_after);
    require(!compute_suspended(), label + ": scenario started under HOLD");
    Coordinator coordinator;
    const auto ticket = coordinator.publish(make_job(from_cols));
    Hold hold;
    Ticket replacement;
    int simulated = 0;
    int ready = 0;
    int replay_calls = 0;
    const auto scan = [&](std::uint32_t count, const NextPanel& next) {
        require(count == package_size, label + ": unexpected scan size");
        std::vector<int> hits;
        for (std::uint32_t i = 0; i < count; ++i) {
            const auto* panel = next();
            if (!panel) break;
            require(panel->shape.rows == 1536 && panel->shape.cols == from_cols &&
                    panel->signal_attempt == static_cast<std::uint32_t>(simulated),
                    label + ": simulator received the wrong panel");
            ++simulated;
            hits.push_back(-1);
            if (kind == "hold" && simulated == stop_after) hold.request();
            if (kind == "replace" && simulated == stop_after)
                replacement = coordinator.publish(make_job(to_cols));
        }
        return hits;
    };
    auto results = coordinator.run_batch(ticket, pearl_golden::fixed_seed, 0, package_size, scan,
        [&](const fullk::Input&) {
            ++replay_calls;
            return synthetic_miss();
        }, [] { return true; }, [&](const Result& result) {
            require(matches(result.ticket, ticket, ready) && coordinator.current(result.ticket) &&
                    result.status == Status::miss && !result.share && result.error.empty() &&
                    result.tiles_scanned == expected_tiles(from_cols),
                    label + ": ready delivered an invalid or out-of-order result");
            ++ready;
        });
    if (kind == "hold") hold.finish();
    require(replay_calls == 0, label + ": miss-only scan invoked winner replay");
    auto summary = summarize(coordinator, ticket, label, "B", kind, from_cols, to_cols,
                             stop_after, results, simulated, ready);
    if (kind == "replace") {
        require(replacement.job && replacement.generation > ticket.generation &&
                replacement.job->shape.rows == 1536 && replacement.job->shape.cols == to_cols &&
                coordinator.current(replacement) && coordinator.cancelled(ticket),
                label + ": generation replacement did not retire the batch");
        summary.next_index = 0;
        check_next(coordinator, replacement, 0, -1, label + "-new-generation");
    } else {
        if (kind == "hold") resume_compute();
        summary.next_index = package_size;
        check_next(coordinator, ticket, package_size, kind == "hold" ? stop_after : -1, label + "-resume");
    }
    record_summary(std::move(summary));
}

void run_serial_case(int cols, int stop_after, const std::string& kind) {
    const auto label = kind + "-C-" + std::to_string(cols) + "-p" + std::to_string(stop_after);
    require(!compute_suspended(), label + ": scenario started under HOLD");
    Coordinator coordinator;
    const auto ticket = coordinator.publish(make_job(cols));
    Hold hold;
    std::vector<Result> results;
    int simulated = 0;
    int ready = 0;
    for (std::uint32_t index = 0; index < package_size; ++index) {
        // Unlike the forced four calls, the engine can see HOLD before the next request.
        if (kind == "cutoff" && compute_suspended()) break;
        int prepared = 0;
        int admissions = 0;
        Ticket bound;
        auto result = coordinator.run_attempt(ticket, pearl_golden::fixed_seed, index,
            [&](const fullk::Input& input) {
                require(matches(bound, ticket, index) && coordinator.current(bound),
                        label + ": serial compute lost its current bound ticket");
                require(input.shape.rows == 1536 && input.shape.cols == cols &&
                        input.signal_attempt == index && index == static_cast<std::uint32_t>(simulated),
                        label + ": serial simulator received wrong input");
                ++simulated;
                if (simulated == stop_after) hold.request();
                return synthetic_miss();
            }, [&](Stage stage, const Ticket& observed) {
                if (stage == Stage::after_prepare) ++prepared;
                if (stage == Stage::before_compute) bound = observed;
            }, true, [&] {
                ++admissions;
                return true;
            });
        if (result.status == Status::miss) ++ready;
        results.push_back(std::move(result));
        if (index + 1 == static_cast<std::uint32_t>(stop_after)) hold.finish();
        require(prepared == 1 && admissions == (results.back().status == Status::miss ? 1 : 0),
                label + ": unexpected preparation or admission count");
    }
    auto summary = summarize(coordinator, ticket, label, "C", kind, cols, cols,
                             stop_after, results, simulated, ready);
    if (stop_after) resume_compute();
    summary.next_index = static_cast<std::uint32_t>(results.size());
    const int rejected = kind == "cutoff" ? stop_after - 1 : kind == "hold" ? stop_after : -1;
    check_next(coordinator, ticket, summary.next_index, rejected, label + "-resume");
    record_summary(std::move(summary));
}

} // namespace

int main() {
    try {
        require(pearl_golden::fixtures.back().cert_version == 3, "fixture is not synthetic v3");
        for (const int cols : {5120, 6016}) {
            for (const int stop_after : {1, 3}) {
                run_batch_case(cols, cols, stop_after, "hold");
                run_serial_case(cols, stop_after, "hold");
            }
            run_batch_case(cols, cols, 0, "full");
            run_serial_case(cols, 0, "full");
        }
        for (const int from_cols : {5120, 6016}) {
            const int to_cols = from_cols == 5120 ? 6016 : 5120;
            for (const int stop_after : {1, 3}) run_batch_case(from_cols, to_cols, stop_after, "replace");
        }
        require(records.size() == 16 && allowed_probes == 16 && rejected_reuses == 8,
                "scenario or next-index probe totals differ");
        require(totals.requested == 64 && totals.reserved == 64 && totals.simulated == 40 &&
                totals.misses == 32 && totals.ready == 32 && totals.cancelled == 32 &&
                totals.tiles == 2138112 && handoffs == 0,
                "aggregate prefix accounting or zero-handoff contract differs");
        // Preserve the original 16-case comparison above. In these four controls
        // the caller actually stops issuing requests when HOLD is visible.
        for (const int cols : {5120, 6016})
            for (const int stop_after : {1, 3}) run_serial_case(cols, stop_after, "cutoff");
        require(records.size() == 20 && allowed_probes == 20 && rejected_reuses == 12 &&
                totals.requested == 72 && totals.reserved == 72 && totals.simulated == 48 &&
                totals.misses == 40 && totals.ready == 40 && totals.cancelled == 32 &&
                totals.tiles == 2672640 && handoffs == 0, "cutoff controls differ");
        require(!compute_suspended(), "test left compute suspended");
        std::cout << "{\"schema\":\"neuro.geo1_prefix.v2\",\"status\":\"pass\",\"checks\":"
                  << checks << ",\"cases\":" << records.size() << ",\"requested\":"
                  << totals.requested << ",\"reserved\":" << totals.reserved << ",\"simulated\":"
                  << totals.simulated << ",\"misses\":" << totals.misses << ",\"ready\":"
                  << totals.ready << ",\"cancelled\":" << totals.cancelled << ",\"tiles\":"
                  << totals.tiles << ",\"allowed_probes\":" << allowed_probes
                  << ",\"rejected_reuses\":" << rejected_reuses << ",\"handoffs\":" << handoffs
                  << ",\"observations\":[";
        for (std::size_t i = 0; i < records.size(); ++i) {
            if (i) std::cout << ',';
            std::cout << records[i];
        }
        std::cout << "]}\n";
        return 0;
    } catch (const std::exception& error) {
        std::cerr << "geo1_prefix: " << error.what() << '\n';
        return 1;
    }
}
