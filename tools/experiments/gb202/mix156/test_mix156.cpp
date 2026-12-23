// SPDX-License-Identifier: MIT
#include "neuro/compute_suspend.hpp"
#include "neuro/inference_gate.hpp"
#include "neuro/miner_ledger.hpp"
#include "neuro/mining_job.hpp"
#include "fixtures/pearl_golden.hpp"

#include <atomic>
#include <chrono>
#include <filesystem>
#include <iostream>
#include <sstream>
#include <stdexcept>
#include <string>
#include <thread>
#include <vector>
#include <unistd.h>

namespace {
namespace fs = std::filesystem;
using namespace neuro;
using namespace neuro::host;
using Clock = std::chrono::steady_clock;
const std::string worker_generation(32, 'd');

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
    TempDir() {
        const auto stamp = Clock::now().time_since_epoch().count();
        path = fs::temp_directory_path() / ("mix156-" + std::to_string(stamp));
        require(fs::create_directory(path), "cannot create test directory");
    }
    ~TempDir() { std::error_code error; fs::remove_all(path, error); }
};

Job job() {
    Job value;
    value.job_id = "mix156";
    value.connection = 7;
    value.cert_version = 3;
    value.shape = {128, 128};
    value.header = pearl_golden::fixed_header;
    value.target.fill(0xff);
    value.target[0] = value.target[1] = 0;
    value.target[2] = 0x1f;
    return value;
}

struct Hit {
    int winner;
    fullk::Result selected;
};

Hit make_hit(Coordinator& reference, const Job& value, const Seed& seed) {
    fullk::Result dense;
    const auto genuine = reference.run_attempt(reference.publish(value), seed, 0,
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

struct Control {
    int fd[2]{-1, -1};
    Control() { require(::pipe(fd) == 0, "control pipe"); }
    ~Control() {
        if (fd[0] >= 0) ::close(fd[0]);
        if (fd[1] >= 0) ::close(fd[1]);
    }
    void send(int seq, int duty) const {
        const auto ms = std::chrono::duration_cast<std::chrono::milliseconds>(
            std::chrono::system_clock::now().time_since_epoch()).count();
        const auto line = "NIF1 " + std::to_string(ms) + " " + std::to_string(seq)
                        + " " + std::to_string(duty) + (seq == 1 ? " 1\n" : " 0\n");
        require(::write(fd[1], line.data(), line.size()) == static_cast<ssize_t>(line.size()),
                "control write failed");
    }
    void close_writer() {
        require(::close(fd[1]) == 0, "control close failed");
        fd[1] = -1;
    }
};

struct Evidence { bool hold = false, work = false; };
Evidence drain_evidence(const std::string& text, std::uint64_t expected_tiles) {
    Evidence evidence;
    std::istringstream lines(text);
    std::string line;
    while (std::getline(lines, line)) {
        std::istringstream input(line);
        std::string tag, generation;
        int seq;
        std::int64_t seen, admitted, submit, done, ack;
        std::uint64_t tiles;
        if (!(input >> tag) || tag != "NDRAIN2") continue;
        require(bool(input >> seq >> seen >> admitted >> submit >> done >> ack >> tiles >> generation),
                "malformed NDRAIN2 record");
        if (seq != 3) continue;
        evidence.hold = true;
        if (tiles == expected_tiles && generation == worker_generation && admitted > 0
                && admitted <= submit && submit <= done && done <= seen && seen <= ack)
            evidence.work = true;
    }
    return evidence;
}

void exercise(bool close_during_replay) {
    TempDir dir;
    Control control;
    std::stringbuf storage;
    std::ostream events(&storage);
    std::atomic<int> duty{-1};
    std::atomic<std::uint64_t> tiles{0};
    InferenceGate gate({}, duty, nullptr, &events, control.fd[0], &tiles, worker_generation);
    control.send(1, 0);
    control.send(2, 1000);
    std::atomic<bool> stop{false};
    require(gate.wait(stop) && !compute_suspended(), "initial grant was not admitted");
    storage.str(std::string{});
    events.clear();

    const auto value = job();
    MinerLedger ledger(dir.path / "ledger", "mix156-test");
    const auto plan = ledger.claim(value);
    Coordinator reference;
    const auto hit = make_hit(reference, value, plan.seed);
    for (std::uint32_t i = 0; i < 3; ++i) ledger.reserve_attempt(plan.series, i, true);
    Coordinator coordinator;
    const auto ticket = coordinator.publish(value);
    unsigned delivered = 0, replays = 0;
    bool second_issued = false, scanning = true;
    Clock::time_point begin;
    const auto expected_tiles = 2 * fullk::tile_count(value.shape);
    const auto results = coordinator.run_batch(ticket, plan.seed, 0, 3,
        [&](std::uint32_t count, const NextPanel& next) {
            require(count == 3 && next() && next(), "mixed batch did not issue its prefix");
            begin = gate.begin_panel();
            control.send(3, 0);
            second_issued = next() != nullptr;
            scanning = false;
            return std::vector<int>{hit.winner, -1};
        },
        [&](const fullk::Input&) {
            ++replays;
            require(!drain_evidence(storage.str(), expected_tiles).work,
                    "work NDRAIN2 preceded replay");
            if (close_during_replay) control.close_writer();
            return hit.selected;
        },
        [&] {
            if (scanning) return !stop.load() && gate.panel_available();
            if (!coordinator.current(ticket)) return false;
            // The fixture has already established a fresh HOLD for replay.
            // Closing the channel later happens inside the admitted replay.
            return true;
        },
        [&](const Result& result) {
            require(!drain_evidence(storage.str(), expected_tiles).work,
                    "work NDRAIN2 preceded ready accounting");
            require(result.ticket.attempt && result.ticket.attempt->index == delivered,
                    "ready skipped or repeated an index");
            if (result.status == Status::found)
                ledger.finish(plan.series, delivered, AttemptOutcome::found);
            else {
                require(result.status == Status::miss, "unexpected ready outcome");
                ledger.finish(plan.series, delivered, AttemptOutcome::miss);
            }
            ++delivered;
        });
    require(!second_issued && delivered == 2 && replays == 1,
            "mixed batch changed issued work or replay count");
    require(results.size() == 3 && results[0].status == Status::found && results[0].share
            && results[1].status == Status::miss && results[2].status == Status::cancelled,
            "mixed hit/miss/cancelled outcomes changed");
    ledger.finish(plan.series, 2, AttemptOutcome::cancelled);
    const auto epoch = ledger.next_connection();

    gate.finish(begin);
    tiles.store(expected_tiles);
    try {
        gate.confirm_attempt(true);
    } catch (...) {
        require(close_during_replay, "valid HOLD rejected completed work");
    }
    const auto evidence = drain_evidence(storage.str(), expected_tiles);
    require(!compute_suspended(), "mixed gate unexpectedly used cooperative suspension");
    if (close_during_replay) {
        require(!evidence.work, "channel loss produced successful work ACK");
        require(storage.str().find("NPIPE1 CLOSED ") != std::string::npos,
                "channel closure was not observed");
    } else {
        require(evidence.hold && evidence.work, "valid mixed batch missed work NDRAIN2");
        unsigned commits = 0;
        const auto sink = [&](const Share&) { ++commits; return true; };
        require(coordinator.commit(results[0], sink) && commits == 1
                && !coordinator.commit(results[0], sink) && commits == 1
                && !coordinator.commit(results[1], sink) && commits == 1,
                "mixed results were not committed exactly once");
        ledger.intent(plan.series, 0, epoch, 11);
        ledger.response(plan.series, 0, epoch, 11, true);
        rejects([&] { ledger.response(plan.series, 0, epoch, 11, true); },
                "duplicate ACK accepted");
    }
    rejects([&] { ledger.intent(plan.series, 1, epoch, 12); },
            "miss reached send intent");
    rejects([&] { ledger.intent(plan.series, 2, epoch, 13); },
            "cancelled tail reached send intent");
    const auto next = ledger.claim(value);
    require(next.series == plan.series && next.seed == plan.seed && next.index == 3,
            "mixed journal reused or skipped a position");
    rejects([&] { ledger.finish(plan.series, 2, AttemptOutcome::cancelled); },
            "cancelled tail was settled twice");
}

} // namespace

int main() try {
    exercise(false);
    exercise(true);
    std::cout << "PASS MIX156: hit+miss+cancelled tail, single accounting, no premature work NDRAIN2, channel-loss ACK blocked\n";
    return 0;
} catch (const std::exception& error) {
    std::cerr << "MIX156: " << error.what() << '\n';
    return 1;
}
