// SPDX-License-Identifier: MIT
// An isolated cancellation must survive a later, independently completed miss.
#include "neuro/miner_ledger.hpp"
#include <filesystem>
#include <iostream>
#include <stdexcept>
using namespace neuro::host;

int main(int argc, char** argv) {
    if (argc != 2 || std::filesystem::exists(argv[1])) return 2;
    Job job;
    job.job_id = "mixed141";
    job.connection = 7;
    job.gzip = true;
    job.cert_version = 3;
    job.shape = {128, 128};
    job.target[2] = 8;
    for (std::size_t i = 0; i < job.header.size(); ++i)
        job.header[i] = static_cast<std::uint8_t>(i + 3);
    std::uint64_t id;
    {
        MinerLedger ledger(argv[1], "mixed141");
        id = ledger.claim(job, true, false).series;
        for (unsigned i = 0; i < 3; ++i) ledger.reserve_attempt(id, i, true);
        ledger.finish(id, 0, AttemptOutcome::miss);
        ledger.finish(id, 1, AttemptOutcome::cancelled);
        ledger.finish(id, 2, AttemptOutcome::miss);
        // No clean disconnect. Only durable checkpoints survive.
    }
    MinerLedger recovered(argv[1], "mixed141");
    const auto plan = recovered.claim(job);
    if (plan.series == id && plan.index == 3) {
        for (unsigned i = 3; i < 64; ++i) {
            recovered.reserve_attempt(id, i, true);
            recovered.finish(id, i, AttemptOutcome::miss);
        }
    }
    auto totals = recovered.folded();
    std::cout << "same_series=" << (plan.series == id) << " index=" << plan.index
              << " cancelled=" << totals.cancelled << " interrupted=" << totals.interrupted
              << " misses=" << totals.misses << '\n';
    return !(plan.series == id && plan.index == 3 && totals.cancelled == 1 &&
             totals.interrupted == 0 && totals.misses == 63);
}
