// SPDX-License-Identifier: MIT
#pragma once

#include "neuro/mining_job.hpp"
#include "neuro/search_journal.hpp"

#include <cstdint>
#include <filesystem>
#include <memory>
#include <string>

namespace neuro::host {

// Production search state. This is not the replay journal: old
// neuro.search_journal.v1 files stay on SearchJournal and are never opened here.
//
// A series seed is reserved before its first attempt, and each attempt index is
// reserved before compute. Restart does not reuse either. An intent without a
// response becomes uncertain and is never submitted again. Settled series are
// folded into counters. Under job churn, inactive counters and exact consumed
// prefixes move into hashed pages in the adjacent <journal>.cold directory.
// Keep that directory with the checkpoint and back up both with the writer
// closed. Each checkpoint/page is bounded by 4 MiB. bytes() and frames()
// describe the main checkpoint, excluding the cold directory.
// A torn tail fails closed. The parent directory must already exist.
struct MinerPlan {
    std::uint64_t series = 0;
    Seed seed{};
    std::uint32_t index = 0;
};

// Only full series retired by an accounting-aware writer. Open attempts,
// old unclassified history and speculative future series are not included.
struct FoldedAttempts {
    std::uint64_t misses = 0;
    std::uint64_t accepted = 0;
    std::uint64_t cancelled = 0;
    std::uint64_t rejected = 0;
    std::uint64_t discarded = 0;
    std::uint64_t interrupted = 0;
    std::uint64_t errors = 0;
};

class MinerLedger {
public:
    explicit MinerLedger(const std::filesystem::path& path, std::string peer_scope);
    ~MinerLedger();
    MinerLedger(const MinerLedger&) = delete;
    MinerLedger& operator=(const MinerLedger&) = delete;

    std::uint64_t next_connection();
    std::uint64_t connection() const;

    // Continues an open series for this job or durably reserves the next seed.
    // Connection and gzip are transport and do not change the job identity.
    // With precover_new, publish a new seed and its on-disk group reservation
    // atomically. Before launching, callers still run reserve_attempt to track
    // the exact prefix and refresh any coverage superseded by another write.
    // Standalone batch mode may also precover up to seven subsequent series
    // for this fingerprint. A crash can skip that entire window. In memory
    // each seed is claimed individually and lose_connection saves exact progress.
    MinerPlan claim(const Job& job, bool precover_new = false, bool precover_window = false);
    // Sequential compute can reserve the rest of the series on disk. A crash
    // then consumes that tail; the in-memory prefix stays exact. An ordinary
    // checkpoint (including an ACK) always supersedes the grouped reservation.
    void reserve_attempt(std::uint64_t series, std::uint32_t index, bool reserve_group = false);
    // After enqueueing the last group of an exhausted window, precover
    // seven more series while the device works. In-memory counters and
    // the order of reserve/finish/intent are unchanged. A superseding
    // write (including a late ACK) makes this a no-op.
    bool extend_window(std::uint64_t series);
    // After group coverage is superseded, already reserved grouped misses
    // may share a checkpoint until the last in-flight sibling completes.
    // Found, send intent and terminal network transitions always persist.
    void finish(std::uint64_t series, std::uint32_t index, AttemptOutcome outcome);
    void intent(std::uint64_t series, std::uint32_t index, std::uint64_t connection, int request_id);
    void response(std::uint64_t series, std::uint32_t index, std::uint64_t connection,
                  int request_id, bool accepted);
    void uncertain(std::uint64_t series, std::uint32_t index);
    // Every unmatched intent on this connection becomes uncertain. Call even
    // without pending sends on clean shutdown to persist the exact prefix.
    void lose_connection(std::uint64_t connection);

    bool healthy() const noexcept;
    std::uint64_t bytes() const;
    std::uint64_t frames() const;
    // Runtime totals. For final evidence first flush via lose_connection,
    // verify the checkpoint and add its explicit tail exactly once.
    FoldedAttempts folded() const;
    std::string report_json() const;

private:
    struct Impl;
    std::unique_ptr<Impl> impl_;
};

} // namespace neuro::host
