// SPDX-License-Identifier: MIT
#include "neuro/miner_ledger.hpp"

#include <chrono>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <string>

namespace {
namespace fs = std::filesystem;
using namespace neuro::host;
std::size_t checks = 0;

void require(bool value, const std::string& message) {
    if (!value) throw std::runtime_error(message);
    ++checks;
}
template<class F> void rejects(F&& action, const std::string& name) {
    try { action(); }
    catch (const std::exception&) { ++checks; return; }
    throw std::runtime_error(name + " was accepted");
}

struct TemporaryDirectory {
    fs::path root;
    TemporaryDirectory() {
        const auto now = std::chrono::high_resolution_clock::now().time_since_epoch().count();
        for (unsigned i = 0; i < 100; ++i) {
            auto path = fs::temp_directory_path() / ("neuro-miner-ledger-" + std::to_string(now) + "-" + std::to_string(i));
            if (fs::create_directory(path)) { root = std::move(path); return; }
        }
        throw std::runtime_error("cannot allocate temporary test directory");
    }
    ~TemporaryDirectory() { std::error_code error; fs::remove_all(root, error); }
};

Job job(const std::string& id = "job-a") {
    Job value;
    value.job_id = id;
    value.connection = 7;
    value.gzip = true;
    value.cert_version = 3;
    value.shape = {128, 128};
    value.target[2] = 8;
    for (std::size_t i = 0; i < value.header.size(); ++i)
        value.header[i] = static_cast<std::uint8_t>(i + 3);
    return value;
}

void continuation(const fs::path& path) {
    std::uint64_t series = 0;
    {
        MinerLedger ledger(path, "miner-test");
        require(ledger.next_connection() == 1, "first connection");
        const auto first = ledger.claim(job());
        series = first.series;
        require(first.index == 0, "first index");
        ledger.reserve_attempt(series, 0);
        ledger.finish(series, 0, AttemptOutcome::miss);
        const auto second = ledger.claim(job());
        require(second.series == series && second.index == 1, "second index stays on the series");
        ledger.reserve_attempt(series, 1);
    }
    MinerLedger again(path, "miner-test");
    const auto third = again.claim(job());
    require(third.series == series && third.index == 2, "restart continues after the spent prefix");
    rejects([&] { again.reserve_attempt(series, 1); }, "spent index");
}

void uncertain_is_not_resubmitted(const fs::path& path) {
    std::uint64_t series = 0;
    {
        MinerLedger ledger(path, "miner-test");
        require(ledger.next_connection() == 1, "connection");
        const auto plan = ledger.claim(job());
        series = plan.series;
        ledger.reserve_attempt(series, 0);
        ledger.finish(series, 0, AttemptOutcome::found);
        ledger.intent(series, 0, ledger.connection(), 2);
    }
    MinerLedger again(path, "miner-test");
    require(again.report_json().find("\"uncertain\":1") != std::string::npos, "reopen keeps the uncertain share");
    rejects([&] { again.response(series, 0, 1, 2, true); }, "uncertain response");
    const auto next = again.claim(job());
    require(next.series == series && next.index == 1, "uncertain index is not claimed again");
    again.reserve_attempt(series, 1);
    again.finish(series, 1, AttemptOutcome::found);
    again.next_connection();
    rejects([&] { again.intent(series, 1, 1, 3); }, "old connection cannot send");
}

void long_run_stays_bounded(const fs::path& path) {
    {
        MinerLedger ledger(path, "miner-test");
        std::uint64_t previous = 0;
        for (int series_index = 0; series_index < 65; ++series_index) {
            std::uint64_t series = 0;
            for (std::uint32_t index = 0; index < 64; ++index) {
                const auto plan = ledger.claim(job());
                require(plan.index == index, "series index");
                if (index == 0) {
                    require(plan.series != previous, "new series");
                    series = plan.series;
                    previous = series;
                } else {
                    require(plan.series == series, "same series");
                }
                ledger.reserve_attempt(plan.series, index);
                ledger.finish(plan.series, index, AttemptOutcome::miss);
            }
        }
        require(ledger.bytes() < 4ull * 1024ull * 1024ull, "ledger exceeded 4 MiB");
        require(ledger.frames() <= 32768, "frame cap");
        require(ledger.healthy(), "healthy after compact");
    }
    MinerLedger again(path, "miner-test");
    const auto plan = again.claim(job());
    require(plan.index == 0, "settled history opens the next series");
    require(again.bytes() < 4ull * 1024ull * 1024ull, "reopen stays under 4 MiB");
}

void failures(const fs::path& dir) {
    const auto empty = dir / "empty.ledger";
    { std::ofstream file(empty, std::ios::binary); file << ""; }
    rejects([&] { MinerLedger ledger(empty, "miner-test"); }, "empty ledger");
    const auto torn = dir / "torn.ledger";
    {
        MinerLedger ledger(torn, "miner-test");
        (void)ledger.claim(job());
    }
    {
        std::ofstream file(torn, std::ios::binary | std::ios::app);
        file << "xxxx";
    }
    rejects([&] { MinerLedger ledger(torn, "miner-test"); }, "torn tail");
    const auto locked = dir / "locked.ledger";
    MinerLedger first(locked, "miner-test");
    rejects([&] { MinerLedger second(locked, "miner-test"); }, "second writer");
    const auto scoped = dir / "scope.ledger";
    { MinerLedger ledger(scoped, "one"); }
    rejects([&] { MinerLedger ledger(scoped, "two"); }, "scope mismatch");
}

} // namespace

int main() {
    try {
        TemporaryDirectory dir;
        continuation(dir.root / "continue.ledger");
        uncertain_is_not_resubmitted(dir.root / "uncertain.ledger");
        failures(dir.root);
        long_run_stays_bounded(dir.root / "long.ledger");
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
    std::cout << "miner ledger checks: " << checks << '\n';
    return 0;
}
