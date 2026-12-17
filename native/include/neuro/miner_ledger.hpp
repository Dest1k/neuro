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
// folded into a checkpoint so the file stays within 4 MiB and 32768 frames.
// A torn tail fails closed. The parent directory must already exist.
struct MinerPlan {
    std::uint64_t series = 0;
    Seed seed{};
    std::uint32_t index = 0;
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
    MinerPlan claim(const Job& job);
    void reserve_attempt(std::uint64_t series, std::uint32_t index);
    void finish(std::uint64_t series, std::uint32_t index, AttemptOutcome outcome);
    void intent(std::uint64_t series, std::uint32_t index, std::uint64_t connection, int request_id);
    void response(std::uint64_t series, std::uint32_t index, std::uint64_t connection,
                  int request_id, bool accepted);
    void uncertain(std::uint64_t series, std::uint32_t index);
    // Every unmatched intent on this connection becomes uncertain.
    void lose_connection(std::uint64_t connection);

    bool healthy() const noexcept;
    std::uint64_t bytes() const;
    std::uint64_t frames() const;
    std::string report_json() const;

private:
    struct Impl;
    std::unique_ptr<Impl> impl_;
};

} // namespace neuro::host
