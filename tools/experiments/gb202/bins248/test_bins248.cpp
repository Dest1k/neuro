// SPDX-License-Identifier: MIT
// Synthetic inputs and an empty disposable directory. No miner or CUDA calls.
#include "stages.hpp"
#include "neuro/miner_ledger.hpp"
#include <cassert>
#include <limits>
#include <stdexcept>
#include <thread>
#include <type_traits>

int main(int argc, char** argv) {
    using namespace neuro::host;
    using namespace profile212;
    using bins248::Site;
    static_assert(!std::is_copy_constructible_v<bins248::Sample>);
    static_assert(!std::is_move_constructible_v<bins248::Sample>);
    if (argc != 2 || std::filesystem::exists(argv[1])) return 2;

    Window probe;
    probe.anchor = 1;
    probe.begin(12000000000ULL);  // Last excluded nanosecond.
    assert(current == &scratch);
    MinerLedger ledger(argv[1], "synthetic248");
    assert(scratch.rewrite.calls == 1);
    probe.begin(12000000001ULL);
    {
        PROFILE212_SCOPE(loop);
        std::thread second([&] {
            ledger.next_connection();  // Local ledger epoch only.
            assert(current == &scratch && scratch.journal.row().rewrite.calls == 1);
        });
        second.join();
        assert(!current->rewrite.calls && !current->journal.row().rewrite.calls);
        Job job;
        job.job_id = "test248";
        job.connection = 1;
        job.gzip = true;
        job.cert_version = 3;
        job.shape = {128, 128};
        job.target[2] = 8;
        std::uint64_t id = 0;
        for (int i = 0; i < 9; ++i) {
            job.header[0] = static_cast<std::uint8_t>(i + 1);
            id = ledger.claim(job).series;
        }
        try {
            ledger.reserve_attempt(id, 1, true);  // Gap. Must unwind the site.
            return 3;
        } catch (const std::exception&) {
            assert(current->journal.site == Site::other && !current->journal.inside);
        }
        for (unsigned i = 0; i < 3; ++i) ledger.reserve_attempt(id, i, true);
        ledger.finish(id, 0, AttemptOutcome::miss);  // Covered. No write.
        ledger.cancel_suffix(id, 1, 3);
        ledger.reserve_attempt(id, 3, false);
        ledger.finish(id, 3, AttemptOutcome::miss);
        // Synthetic volume markers for the existing PROFILE212 parser.
        current->batch_enqueue.add(0);
        current->batch_sync.add(0);
        probe.complete(1, 61440);
    }
    probe.end(68000000000ULL);
    probe.begin(68000000001ULL);  // First excluded nanosecond.
    assert(current == &scratch);
    ledger.next_connection();
    assert(probe.stats.rewrite.calls == 13 && probe.stats.file_sync.calls == 14);
    probe.stats.print();

    Window fresh;
    fresh.anchor = 1;
    fresh.begin(12000000001ULL);
    assert(!current->rewrite.calls && !current->journal.row().rewrite.calls);
    current->rewrite.calls = std::numeric_limits<std::uint64_t>::max();
    try {
        bins248::Bind owner(current->journal.site, Site::finish);
        bins248::Bind writing(current->journal.inside, true);
        bins248::Sample sample(current->rewrite, current->journal.row().rewrite);
        throw 1;
    } catch (int) {}
    assert(current->journal.site == Site::other && !current->journal.inside);
    assert(current->rewrite.overflow && !current->journal.row().rewrite.calls);
    assert(current->journal.rows[static_cast<unsigned>(Site::finish)].rewrite.calls == 1);
}
