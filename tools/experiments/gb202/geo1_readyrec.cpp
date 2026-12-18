// SPDX-License-Identifier: MIT
#include "neuro/miner_ledger.hpp"
#include "fixtures/pearl_golden.hpp"

#include <chrono>
#include <cstdint>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <iterator>
#include <sstream>
#include <stdexcept>
#include <string>
#include <vector>

namespace {
namespace fs = std::filesystem;
using namespace neuro::host;

std::size_t checks = 0;
int snapshots = 0;
int continuation_probes = 0;
int duplicate_rejections = 0;
int current_guards = 0;
int window_crashes = 0;
int group_only_crashes = 0;
struct Reservation {
    const char* name;
    bool grouped;
    bool window;
};
constexpr Reservation ordinary{"ordinary", false, false};
constexpr Reservation modes[] = {
    ordinary, {"grouped", true, true}, {"group_only", true, false}
};

std::vector<std::string> records;

void require(bool condition, const std::string& message) {
    if (!condition) throw std::runtime_error(message);
    ++checks;
}

void reject_repeat(MinerLedger& ledger, std::uint64_t series, std::uint32_t index,
                   bool grouped, bool retired) {
    try {
        ledger.reserve_attempt(series, index, grouped);
    } catch (const std::runtime_error& error) {
        const auto* expected = retired ? "miner ledger: unknown series"
                                       : "miner ledger: attempt is already consumed, skipped or exhausted";
        require(ledger.healthy() && std::strcmp(error.what(), expected) == 0,
                "unexpected reason for rejecting reservation");
        return;
    }
    throw std::runtime_error("repeated reservation accepted for index " + std::to_string(index));
}

struct TemporaryDirectory {
    fs::path root;
    TemporaryDirectory() {
        const auto now = std::chrono::high_resolution_clock::now().time_since_epoch().count();
        for (unsigned i = 0; i < 100; ++i) {
            const auto path = fs::temp_directory_path() /
                ("neuro-geo1-readyrec-" + std::to_string(now) + "-" + std::to_string(i));
            if (fs::create_directory(path)) { root = path; return; }
        }
        throw std::runtime_error("cannot allocate isolated journal directory");
    }
    ~TemporaryDirectory() { std::error_code error; fs::remove_all(root, error); }
};

Job make_job(int cols) {
    Job job;
    job.job_id = "offline-readyrec-v3";
    job.header = neuro::pearl_golden::fixed_header;
    job.target[2] = 0x08;
    job.cert_version = 3;
    job.shape = {1536, cols};
    job.connection = 1;
    return job;
}

struct Reader {
    const std::uint8_t* data;
    std::size_t size;
    std::size_t at = 0;
    std::uint8_t u8() {
        require(at < size, "truncated checkpoint");
        return data[at++];
    }
    std::uint32_t u32() {
        std::uint32_t value = 0;
        for (unsigned i = 0; i < 4; ++i) value |= std::uint32_t(u8()) << (8 * i);
        return value;
    }
    std::uint64_t u64() {
        std::uint64_t value = 0;
        for (unsigned i = 0; i < 8; ++i) value |= std::uint64_t(u8()) << (8 * i);
        return value;
    }
    void skip(std::size_t count) {
        require(count <= size - at, "truncated checkpoint field");
        at += count;
    }
};

struct Image {
    std::uint64_t next_series = 0;
    std::size_t misses = 0;
    std::size_t running = 0;
};

// This projection is specific to one fresh job, its first series and four misses.
// The ledger itself verifies the checkpoint checksum when opening each copy.
Image read_image(const fs::path& path, int finished, Reservation coverage, bool reopened) {
    std::ifstream input(path, std::ios::binary);
    const std::string bytes{std::istreambuf_iterator<char>(input), std::istreambuf_iterator<char>()};
    require(!input.bad() && bytes.size() == fs::file_size(path) && bytes.size() >= 44 &&
            std::memcmp(bytes.data(), "NMLEDG01", 8) == 0, "invalid synthetic ledger image");
    const auto* raw = reinterpret_cast<const std::uint8_t*>(bytes.data());
    std::uint32_t body_size = 0;
    for (unsigned i = 0; i < 4; ++i) body_size |= std::uint32_t(raw[8 + i]) << (8 * i);
    require(body_size == bytes.size() - 44, "checkpoint length differs");
    Reader reader{raw + 12, body_size};
    require(reader.u8() == 1, "experiment unexpectedly produced cold pages");
    reader.skip(reader.u32());
    reader.skip(32 + 8);
    Image image;
    const auto next_id = reader.u64();
    require(reader.u32() == 1, "expected exactly one job");
    reader.skip(32);  // job fingerprint
    image.next_series = reader.u64();
    require(next_id == (coverage.window ? 9u : 2u) && image.next_series == next_id - 1,
            "global and per-job series counters disagree with reservation");
    const auto open = reader.u32();
    require(open == (coverage.grouped && reopened ? 0u : 1u), "incorrect open series count");
    if (open) {
        require(reader.u64() == 1 && reader.u64() == 0, "wrong series or job ordinal");
        reader.skip(32);  // fingerprint
        reader.skip(reader.u32());
        reader.skip(32);  // seed
        for (int index = 0; index < 64; ++index) {
            const auto reserved = reader.u8();
            const auto outcome = static_cast<AttemptOutcome>(reader.u8());
            require(reader.u8() == 0 && reader.u8() == 0 && reader.u8() == 0 &&
                    reader.u8() == 0 && reader.u64() == 0 && reader.u32() == 0,
                    "unexpected network state");
            require(reserved == (coverage.grouped || index < 4), "reserved prefix differs");
            if (!reserved) continue;
            const bool missed = !coverage.grouped && index < finished;
            const auto tail = reopened ? AttemptOutcome::interrupted : AttemptOutcome::running;
            const auto expected = missed ? AttemptOutcome::miss : tail;
            require(outcome == expected, "wrong outcome at index " + std::to_string(index));
            if (outcome == AttemptOutcome::miss) ++image.misses;
            if (outcome == AttemptOutcome::running) ++image.running;
        }
    }
    require(reader.at == reader.size, "trailing bytes in checkpoint");
    return image;
}

struct SnapshotObservation {
    Image before;
    MinerPlan plan;
};

SnapshotObservation inspect_snapshot(const fs::path& path, const Job& job, Reservation mode,
                                     const MinerPlan& original, int finished, bool disconnected,
                                     const std::string& label) {
    // A disconnect replaces the speculative image with the precise state.
    const auto coverage = disconnected ? ordinary : mode;
    SnapshotObservation observation;
    observation.before = read_image(path, finished, coverage, false);
    {
        MinerLedger recovered(path, "geo1-readyrec");
        require(recovered.healthy(), label + ": recovered ledger is unhealthy");
        read_image(path, finished, coverage, true);
        observation.plan = recovered.claim(job, mode.grouped, mode.window);
        if (coverage.grouped) {
            const auto jump = coverage.window ? 8u : 1u;
            require(observation.plan.series == original.series + jump && observation.plan.index == 0 &&
                    observation.plan.seed != original.seed,
                    label + ": crash did not skip the covered series window");
        } else {
            require(observation.plan.series == original.series && observation.plan.index == 4 &&
                    observation.plan.seed == original.seed,
                    label + ": clean recovery did not continue the exact series prefix");
        }
        require(recovered.report_json().find("\"uncertain\":0") != std::string::npos,
                label + ": callback failure became network uncertainty");
        for (std::uint32_t i = 0; i < 4; ++i)
            reject_repeat(recovered, original.series, i, mode.grouped, coverage.grouped);
        recovered.reserve_attempt(observation.plan.series, observation.plan.index, mode.grouped);
        reject_repeat(recovered, observation.plan.series, observation.plan.index, mode.grouped, false);
        duplicate_rejections += 5;
        ++continuation_probes;
    }
    ++snapshots;
    return observation;
}

void require_same_prefix(const MinerPlan& plan, const MinerPlan& original, const std::string& label) {
    require(plan.series == original.series && plan.index == 4 && plan.seed == original.seed,
            label + ": current process lost the exact series prefix");
}

void run_case(const fs::path& root, int cols, int boundary, bool after_finish, Reservation mode) {
    const auto label = std::to_string(cols) + (after_finish ? "-after-" : "-before-") +
                       std::to_string(boundary) + "-" + mode.name;
    const auto live_path = root / (label + ".live");
    const auto crash_path = root / (label + ".crash");
    const auto clean_path = root / (label + ".clean");
    const auto job = make_job(cols);
    MinerLedger live(live_path, "geo1-readyrec");
    const auto epoch = live.next_connection();
    const auto original = live.claim(job, mode.grouped, mode.window);
    require(epoch == job.connection && original.series == 1 && original.index == 0,
            label + ": unexpected fresh journal");
    for (std::uint32_t index = 0; index < 4; ++index)
        live.reserve_attempt(original.series, index, mode.grouped);

    int finished = 0;
    const auto injected = std::string("synthetic ready exception ") +
                          (after_finish ? "after finish" : "before finish");
    try {
        for (int publication = 1; publication <= 4; ++publication) {
            if (!after_finish && publication == boundary) throw std::runtime_error(injected);
            live.finish(original.series, static_cast<std::uint32_t>(publication - 1), AttemptOutcome::miss);
            ++finished;
            if (after_finish && publication == boundary) throw std::runtime_error(injected);
        }
    } catch (const std::exception& error) {
        require(error.what() == injected, label + ": wrong injected exception");
    }
    require(finished == boundary - (after_finish ? 0 : 1), label + ": finish count differs");

    // Copy before any diagnostic claim or rejected reservation can change the evidence.
    require(!fs::exists(live_path.string() + ".cold"), label + ": unexpected cold state");
    fs::copy_file(live_path, crash_path);
    const auto current = live.claim(job, mode.grouped, mode.window);
    require_same_prefix(current, original, label + "-current");
    for (std::uint32_t i = 0; i < 4; ++i) {
        reject_repeat(live, original.series, i, mode.grouped, false);
        ++current_guards;
    }
    const auto crash = inspect_snapshot(crash_path, job, mode, original, finished, false, label + "-crash");

    live.lose_connection(epoch);
    fs::copy_file(live_path, clean_path);
    require_same_prefix(live.claim(job, mode.grouped, mode.window), original, label + "-after-disconnect");
    const auto clean = inspect_snapshot(clean_path, job, mode, original, finished, true, label + "-clean");
    if (mode.window) ++window_crashes;
    else if (mode.grouped) ++group_only_crashes;

    std::ostringstream out;
    out << "{\"case\":\"" << label << "\",\"cols\":" << cols << ",\"boundary\":" << boundary
        << ",\"failure\":\"" << (after_finish ? "after" : "before")
        << "\",\"reserve\":\"" << mode.name
        << "\",\"finished\":" << finished << ",\"current_index\":" << current.index
        << ",\"crash_persisted_misses\":" << crash.before.misses
        << ",\"crash_running\":" << crash.before.running
        << ",\"crash_job_next_series\":" << crash.before.next_series
        << ",\"crash_series\":" << crash.plan.series << ",\"crash_index\":" << crash.plan.index
        << ",\"clean_persisted_misses\":" << clean.before.misses
        << ",\"clean_running\":" << clean.before.running
        << ",\"clean_job_next_series\":" << clean.before.next_series
        << ",\"clean_series\":" << clean.plan.series << ",\"clean_index\":" << clean.plan.index
        << ",\"uncertain\":0}";
    records.push_back(out.str());
}

} // namespace

int main() {
    TemporaryDirectory temporary;
    try {
        for (const int cols : {5120, 6016})
            for (const int boundary : {1, 3})
                for (const bool after_finish : {false, true})
                    for (const auto& mode : modes)
                        run_case(temporary.root, cols, boundary, after_finish, mode);
        require(records.size() == 24 && snapshots == 48 && continuation_probes == 48 &&
                duplicate_rejections == 240 && current_guards == 96 &&
                window_crashes == 8 && group_only_crashes == 8,
                "journal scenario or duplicate-guard totals differ");
        std::cout << "{\"schema\":\"neuro.geo1_readyrec.v1\",\"status\":\"pass\",\"checks\":"
                  << checks << ",\"cases\":" << records.size() << ",\"snapshots\":" << snapshots
                  << ",\"continuation_probes\":" << continuation_probes
                  << ",\"duplicate_rejections\":" << duplicate_rejections
                  << ",\"current_guards\":" << current_guards
                  << ",\"grouped_window_crashes\":" << window_crashes
                  << ",\"group_only_crashes\":" << group_only_crashes
                  << ",\"network_intents\":0,\"uncertain\":0,\"observations\":[";
        for (std::size_t i = 0; i < records.size(); ++i) {
            if (i) std::cout << ',';
            std::cout << records[i];
        }
        std::cout << "]}\n";
        return 0;
    } catch (const std::exception& error) {
        std::cerr << "geo1_readyrec: " << error.what() << '\n';
        return 1;
    }
}
