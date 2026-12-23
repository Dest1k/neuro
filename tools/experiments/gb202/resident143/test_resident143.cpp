// SPDX-License-Identifier: MIT
#include "neuro/compute_suspend.hpp"
#include "neuro/miner_ledger.hpp"
#include "neuro/mining_job.hpp"
#include "fixtures/pearl_golden.hpp"

#include <array>
#include <atomic>
#include <chrono>
#include <filesystem>
#include <iostream>
#include <stdexcept>
#include <string>
#include <thread>
#include <vector>

namespace {
namespace fs = std::filesystem;
using namespace neuro;
using namespace neuro::host;
using Clock = std::chrono::steady_clock;

#ifdef RESIDENT143_EXPECT_LOSS
constexpr bool expect_loss = true;
#else
constexpr bool expect_loss = false;
#endif

void require(bool condition, const char* message) {
    if (!condition) throw std::runtime_error(message);
}

template<class F> void rejects(F&& action, const char* message) {
    try { action(); }
    catch (const std::exception&) { return; }
    throw std::runtime_error(message);
}

struct TempDir {
    fs::path path;
    explicit TempDir(const std::string& name) {
        const auto stamp = Clock::now().time_since_epoch().count();
        path = fs::temp_directory_path() / ("resident143-" + name + "-" + std::to_string(stamp));
        require(fs::create_directory(path), "cannot create test directory");
    }
    ~TempDir() { std::error_code error; fs::remove_all(path, error); }
};

Job job() {
    Job value;
    value.job_id = "resident143";
    value.connection = 7;
    value.cert_version = 3;
    value.shape = {128, 128};
    value.header = pearl_golden::fixed_header;
    value.target.fill(0xff);
    value.target[0] = value.target[1] = 0;
    value.target[2] = 0x1f;
    return value;
}

AttemptOutcome outcome(Status status) {
    switch (status) {
        case Status::found: return AttemptOutcome::found;
        case Status::miss: return AttemptOutcome::miss;
        case Status::cancelled: return AttemptOutcome::cancelled;
        case Status::error: return AttemptOutcome::error;
    }
    throw std::invalid_argument("unknown attempt status");
}

struct Demand {
    std::atomic<int> acks{0};
    std::thread first, second;

    void start(bool repeat) {
        first = std::thread([this] {
            suspend_compute(false);
            acks.fetch_add(1, std::memory_order_release);
        });
        if (repeat) second = std::thread([this] {
            suspend_compute(false);
            acks.fetch_add(1, std::memory_order_release);
        });
    }
    void join() {
        if (first.joinable()) first.join();
        if (second.joinable()) second.join();
    }
    ~Demand() {
        resume_compute();
        join();
    }
};

void wait_suspended() {
    const auto deadline = Clock::now() + std::chrono::seconds(5);
    while (!compute_suspended()) {
        require(Clock::now() < deadline, "demand did not close admission");
        std::this_thread::yield();
    }
}

void wait_acks(Demand& demand, int expected) {
    const auto deadline = Clock::now() + std::chrono::seconds(5);
    while (demand.acks.load(std::memory_order_acquire) != expected) {
        require(Clock::now() < deadline, "result publication retained the compute lease");
        std::this_thread::yield();
    }
}

void reserve_pair(MinerLedger& ledger, const MinerPlan& plan) {
    ledger.reserve_attempt(plan.series, 0, true);
    ledger.reserve_attempt(plan.series, 1, true);
}

void check_next(MinerLedger& ledger, const Job& value, const MinerPlan& plan,
                std::uint32_t expected = 2) {
    const auto next = ledger.claim(value);
    require(next.series == plan.series && next.seed == plan.seed && next.index == expected,
            "settled prefix was reused or skipped");
    rejects([&] { ledger.finish(plan.series, 1, AttemptOutcome::cancelled); },
            "duplicate cancelled transition accepted");
}

void zero_issue() {
    TempDir dir("zero");
    const auto value = job();
    MinerLedger ledger(dir.path / "ledger", "resident143-test");
    const auto plan = ledger.claim(value);
    reserve_pair(ledger, plan);
    Coordinator coordinator;
    const auto ticket = coordinator.publish(value);
    Demand demand;
    unsigned ready = 0;
    const auto results = coordinator.run_batch(ticket, plan.seed, 0, 2,
        [&](std::uint32_t count, const NextPanel& next) {
            require(count == 2, "zero case changed batch width");
            demand.start(true);
            wait_suspended();
            require(!next(), "suspended producer issued the first panel");
            return std::vector<int>{};
        },
        [](const fullk::Input&) -> fullk::Result { throw std::runtime_error("unexpected replay"); },
        [] { return !compute_suspended(); },
        [&](const Result&) { ++ready; });
    demand.join();
    require(demand.acks == 2, "repeated demand did not drain after zero issue");
    resume_compute();
    require(ready == 0 && results.size() == 2 && results[0].status == Status::cancelled
            && results[1].status == Status::cancelled, "zero issue produced a result");
    ledger.finish(plan.series, 0, AttemptOutcome::cancelled);
    ledger.finish(plan.series, 1, AttemptOutcome::cancelled);
    check_next(ledger, value, plan);
}

void miss_prefix() {
    TempDir dir("miss");
    const auto value = job();
    MinerLedger ledger(dir.path / "ledger", "resident143-test");
    const auto plan = ledger.claim(value);
    reserve_pair(ledger, plan);
    Coordinator coordinator;
    const auto ticket = coordinator.publish(value);
    Demand demand;
    unsigned delivered = 0;
    const auto results = coordinator.run_batch(ticket, plan.seed, 0, 2,
        [&](std::uint32_t count, const NextPanel& next) {
            require(count == 2 && next(), "miss case did not issue its first panel");
            demand.start(false);
            wait_suspended();
            require(!next(), "demand did not stop the next panel");
            return std::vector<int>{-1};
        },
        [](const fullk::Input&) -> fullk::Result { throw std::runtime_error("unexpected miss replay"); },
        [] { return !compute_suspended(); },
        [&](const Result& result) {
            require(result.status == Status::miss, "miss prefix changed status");
            wait_acks(demand, 1);
            ledger.finish(plan.series, delivered, outcome(result.status));
            ++delivered;
        });
    demand.join();
    resume_compute();
    require(delivered == 1 && results[0].status == Status::miss
            && results[1].status == Status::cancelled, "short miss prefix was not preserved");
    ledger.finish(plan.series, 1, AttemptOutcome::cancelled);
    check_next(ledger, value, plan);
}

struct Hit {
    int winner;
    fullk::Result selected;
};

Hit make_hit(Coordinator& reference, const Job& value, const Seed& seed, std::uint32_t index) {
    fullk::Result dense;
    const auto genuine = reference.run_attempt(reference.publish(value), seed, index,
        [&](const fullk::Input& input) {
            dense = fullk::reference(input);
            return dense;
        });
    require(genuine.status == Status::found && genuine.share, "reference did not prove a real hit");
    const auto tile = genuine.share->tile;
    const auto tiles = fullk::tile_count(value.shape);
    Hit hit;
    hit.winner = (tile.row / fullk::hash_rows) * (value.shape.cols / fullk::hash_cols)
               + tile.col / fullk::hash_cols;
    hit.selected.jackpot_evaluated = hit.selected.jackpot_hit = true;
    hit.selected.jackpot_row = tile.row;
    hit.selected.jackpot_col = tile.col;
    hit.selected.winner = fullk::WinnerTranscript{value.shape, tile.row, tile.col, {}};
    for (int i = 0; i < fullk::milestones; ++i)
        hit.selected.winner->words[i] = dense.transcript[
            static_cast<std::size_t>(i) * tiles + static_cast<std::size_t>(hit.winner)];
    return hit;
}

void found_prefix() {
    TempDir dir("found");
    const auto value = job();
    MinerLedger ledger(dir.path / "ledger", "resident143-test");
    const auto plan = ledger.claim(value);
    Coordinator reference;
    std::array<Hit, 2> hits{make_hit(reference, value, plan.seed, 0),
                            make_hit(reference, value, plan.seed, 1)};

    for (std::uint32_t i = 0; i < 3; ++i) ledger.reserve_attempt(plan.series, i, true);
    Coordinator coordinator;
    const auto ticket = coordinator.publish(value);
    Demand demand;
    unsigned delivered = 0, replays = 0;
    std::vector<Status> ready_statuses;
    const auto results = coordinator.run_batch(ticket, plan.seed, 0, 3,
        [&](std::uint32_t count, const NextPanel& next) {
            require(count == 3 && next() && next(), "hit case did not issue two panels");
            demand.start(true);
            wait_suspended();
            require(!next(), "demand did not stop the third panel");
            return std::vector<int>{hits[0].winner, hits[1].winner};
        },
        [&](const fullk::Input&) {
            require(replays < hits.size(), "unexpected extra replay");
            const auto& selected = hits[replays++].selected;
            require(compute_suspended(), "hit replay lost the demand boundary");
            require(demand.acks == 0, "hit replay ran after the demand ACK");
            return selected;
        },
        [] { return !compute_suspended(); },
        [&](const Result& result) {
            if (!expect_loss) wait_acks(demand, 2);
            ready_statuses.push_back(result.status);
            ledger.finish(plan.series, delivered, outcome(result.status));
            ++delivered;
        });
    demand.join();
    require(demand.acks == 2, "repeated demand did not drain after hit replay");
    resume_compute();
    ledger.finish(plan.series, 2, AttemptOutcome::cancelled);
    const auto epoch = ledger.next_connection();

    unsigned commits = 0;
    const auto sink = [&](const Share&) { ++commits; return true; };
    require(ready_statuses.size() == 2 && delivered == 2, "completed hit prefix was not drained");
    if (expect_loss) {
        require(results[0].status == Status::cancelled && results[1].status == Status::cancelled
                && ready_statuses[0] == Status::cancelled && ready_statuses[1] == Status::cancelled
                && replays == 0, "baseline did not reproduce device-hit loss");
        for (const auto& result : results)
            require(!coordinator.commit(result, sink), "cancelled device hit reached commit");
        require(commits == 0, "cancelled hits reached the commit sink");
        rejects([&] { ledger.intent(plan.series, 0, epoch, 11); },
                "lost device hit reached send intent");
    } else {
        require(replays == 2, "candidate skipped a winner replay");
        for (unsigned i = 0; i < 2; ++i) {
            require(results[i].status == Status::found && results[i].share
                    && ready_statuses[i] == Status::found, "candidate lost a verified device hit");
            require(coordinator.commit(results[i], sink) && !coordinator.commit(results[i], sink),
                    "verified device hit was not committed exactly once");
            ledger.intent(plan.series, i, epoch, 11 + static_cast<int>(i));
            ledger.response(plan.series, i, epoch, 11 + static_cast<int>(i), true);
        }
        require(commits == 2, "candidate changed the number of commits");
        rejects([&] { ledger.response(plan.series, 0, epoch, 11, true); },
                "duplicate hit ACK accepted");
    }
    require(results[2].status == Status::cancelled, "unissued suffix was not cancelled");
    check_next(ledger, value, plan, 3);
}

void replacement_between_ready() {
    TempDir dir("replacement");
    const auto value = job();
    MinerLedger ledger(dir.path / "ledger", "resident143-test");
    const auto plan = ledger.claim(value);
    Coordinator reference;
    std::array<Hit, 2> hits{make_hit(reference, value, plan.seed, 0),
                            make_hit(reference, value, plan.seed, 1)};
    reserve_pair(ledger, plan);
    Coordinator coordinator;
    const auto ticket = coordinator.publish(value);
    unsigned delivered = 0, replays = 0;
    const auto results = coordinator.run_batch(ticket, plan.seed, 0, 2,
        [&](std::uint32_t, const NextPanel& next) {
            require(next() && next(), "replacement case did not issue two panels");
            return std::vector<int>{hits[0].winner, hits[1].winner};
        },
        [&](const fullk::Input&) { return hits[replays++].selected; },
        [] { return true; },
        [&](const Result& result) {
            require(result.status == Status::found, "replacement prefix lost its first hit");
            ledger.finish(plan.series, delivered, AttemptOutcome::found);
            ++delivered;
            coordinator.invalidate();
        });
    require(delivered == 1 && replays == (expect_loss ? 1u : 2u),
            "replacement did not stop the ready prefix");
    require(results[0].status == Status::found && results[0].share
            && results[1].status == Status::cancelled && !results[1].share
            && results[1].tiles_scanned == 0 && results[1].error.empty(),
            "unpublished replacement suffix retained a hit");
    require(!coordinator.current(ticket), "replacement left the old ticket current");
    ledger.finish(plan.series, 1, AttemptOutcome::cancelled);
    const auto epoch = ledger.next_connection();
    unsigned commits = 0;
    for (const auto& result : results)
        require(!coordinator.commit(result, [&](const Share&) { ++commits; return true; }),
                "stale result reached commit");
    require(commits == 0, "stale result reached the commit sink");
    rejects([&] { ledger.intent(plan.series, 1, epoch, 12); },
            "unpublished replacement hit reached intent");
    check_next(ledger, value, plan);
}

void admission_error() {
    Coordinator coordinator;
    const auto value = job();
    const auto ticket = coordinator.publish(value);
    Demand demand;
    unsigned ready = 0;
    const auto results = coordinator.run_batch(ticket, pearl_golden::fixed_seed, 0, 1,
        [&](std::uint32_t, const NextPanel& next) {
            require(next(), "admission case did not issue its panel");
            demand.start(false);
            wait_suspended();
            return std::vector<int>{0};
        },
        [](const fullk::Input&) -> fullk::Result { throw std::runtime_error("replay ran past gate error"); },
        [] {
            if (!compute_suspended()) return true;
            throw std::runtime_error("gate failed");
        },
        [&](const Result&) { ++ready; });
    demand.join();
    resume_compute();
    if (expect_loss)
        require(ready == 1 && results[0].status == Status::cancelled,
                "baseline unexpectedly preserved gate error");
    else
        require(ready == 0 && results[0].status == Status::error
                && results[0].error.find("launch admission failed: gate failed") != std::string::npos,
                "candidate hid the launch callback exception");
}

void replay_failure() {
    Coordinator coordinator;
    const auto value = job();
    const auto ticket = coordinator.publish(value);
    Demand demand;
    unsigned ready = 0;
    const auto results = coordinator.run_batch(ticket, pearl_golden::fixed_seed, 0, 1,
        [&](std::uint32_t, const NextPanel& next) {
            require(next(), "replay case did not issue its panel");
            demand.start(false);
            wait_suspended();
            return std::vector<int>{0};
        },
        [](const fullk::Input&) -> fullk::Result { throw std::runtime_error("replay failed"); },
        [] { return !compute_suspended(); },
        [&](const Result&) { ++ready; });
    demand.join();
    resume_compute();
    if (expect_loss)
        require(ready == 1 && results[0].status == Status::cancelled,
                "baseline unexpectedly exposed replay failure");
    else
        require(ready == 0 && results[0].status == Status::error
                && results[0].error.find("arithmetic backend failed: replay failed") != std::string::npos,
                "candidate hid the replay failure");
}

} // namespace

int main() try {
    zero_issue();
    miss_prefix();
    found_prefix();
    replacement_between_ready();
    admission_error();
    replay_failure();
    if (expect_loss)
        std::cout << "PASS RESIDENT143 baseline counterexample: demand lost the device hit\n";
    else
        std::cout << "PASS RESIDENT143 candidate: hit, zero issue, repeated demand and ACK ordering\n";
    return 0;
} catch (const std::exception& error) {
    std::cerr << "RESIDENT143: " << error.what() << '\n';
    return 1;
}
