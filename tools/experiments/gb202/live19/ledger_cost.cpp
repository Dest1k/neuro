// SPDX-License-Identifier: MIT
// Linux CPU fixture for the synthetic folded_outcomes prefix. Link the same
// object against each ledger. Each invocation needs a fresh output directory.
#include "neuro/miner_ledger.hpp"

#include <chrono>
#include <cstdint>
#include <filesystem>
#include <iostream>
#include <stdexcept>
#include <time.h>

namespace {
using namespace neuro::host;
namespace fs = std::filesystem;

Job fixture() {
    Job job;
    job.job_id = "job-a";
    job.connection = 7;
    job.gzip = true;
    job.cert_version = 3;
    job.shape = {128, 128};
    job.target[2] = 8;
    for (std::size_t i = 0; i < job.header.size(); ++i)
        job.header[i] = static_cast<std::uint8_t>(i + 3);
    return job;
}

std::int64_t cpu_ns() {
    timespec t{};
    if (clock_gettime(CLOCK_PROCESS_CPUTIME_ID, &t))
        throw std::runtime_error("cannot read CPU time");
    return t.tv_sec * 1'000'000'000LL + t.tv_nsec;
}

void measure(const fs::path& path) {
    using namespace std::chrono;
    const auto job = fixture();
    MinerPlan tail{};
    std::uint32_t misses = 0, cancelled = 0;
    std::int64_t wall = 0, cpu = 0;
    {
        MinerLedger ledger(path, "miner-test");
        const auto epoch = ledger.next_connection();
        const auto start_cpu = cpu_ns();
        const auto start = steady_clock::now();
        for (unsigned n = 0; n < 48; ++n) {
            tail = ledger.claim(job, true, true);
            if (tail.index != 0) throw std::runtime_error("unexpected live prefix");
            const unsigned count = n == 47 ? 39 : 64;
            for (unsigned i = 0; i < count; ++i) {
                ledger.reserve_attempt(tail.series, i, true);
                const bool cancel = (n == 35 && i == 21) || (n == 47 && i == 38);
                ledger.finish(tail.series, i, cancel ? AttemptOutcome::cancelled : AttemptOutcome::miss);
                if (cancel) ++cancelled;
                else ++misses;
            }
        }
        ledger.lose_connection(epoch);
        wall = duration_cast<nanoseconds>(steady_clock::now() - start).count();
        cpu = cpu_ns() - start_cpu;
        if (!ledger.healthy() || misses != 3045 || cancelled != 2)
            throw std::runtime_error("unexpected outcome sequence");
    }
    // Outside the timed region, verify the exact next position after reopening.
    // Frames and bytes describe the final checkpoint, not cumulative writes.
    MinerLedger reopened(path, "miner-test");
    const auto next = reopened.claim(job);
    if (next.series != tail.series || next.seed != tail.seed || next.index != 39 ||
        reopened.bytes() != fs::file_size(path))
        throw std::runtime_error("checkpoint mismatch");
    std::cout << "{\"wall_ns\":" << wall << ",\"cpu_ns\":" << cpu
              << ",\"reservations\":" << misses + cancelled << ",\"attempts\":" << misses
              << ",\"cancelled\":" << cancelled << ",\"next_index\":" << next.index
              << ",\"frames\":" << reopened.frames() << ",\"bytes\":" << reopened.bytes() << "}\n";
}
} // namespace

int main(int argc, char** argv) try {
    if (argc != 2 || !std::filesystem::create_directory(argv[1]))
        throw std::runtime_error("usage: ledger_cost NEW_DIRECTORY");
    measure(std::filesystem::path(argv[1]) / "sample.ledger");
    return 0;
} catch (const std::exception& e) {
    std::cerr << e.what() << '\n';
    return 1;
}
