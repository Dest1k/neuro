// SPDX-License-Identifier: MIT
#pragma once

#include "neuro/pearl_proof.hpp"

#include <array>
#include <cstdint>
#include <functional>
#include <memory>
#include <mutex>
#include <optional>
#include <string>
#include <vector>

namespace neuro::host {

// One resolved notify. The target is unscaled and big endian. The connection
// identity is local and monotonic; a reconnect must never reuse its old value.
struct Job {
    std::string job_id;
    std::array<std::uint8_t, pearl::header_bytes> header{};
    proof::Target target{};
    int cert_version = 3;
    fullk::Shape shape{128, 128};
    bool gzip = false;
    std::uint64_t connection = 0;
};

using Seed = std::array<std::uint8_t, pearl::attempt_seed_bytes>;
struct AttemptIdentity {
    Seed root_seed{};
    std::uint32_t index = 0;
};

struct Ticket {
    std::uint64_t generation = 0;
    std::shared_ptr<const Job> job;
    // publish returns a job ticket without an attempt. Execution results own
    // an immutable seed/index identity, sealed together with the verified share.
    std::shared_ptr<const AttemptIdentity> attempt;
};

using Compute = std::function<fullk::Result(const fullk::Input&)>;
// Bounded standalone CUDA scan. The callback pulls each panel in order on
// this thread. An empty pointer ends the scan. Each supplied panel has one
// row-major tile index (-1 on miss). Pointers live until the scan returns.
// Finish all outstanding reads and writes even on cancellation or failure.
inline constexpr std::uint32_t batch_limit = 32;
inline constexpr std::uint32_t batch_capacity(fullk::Shape shape) noexcept {
    return fullk::compact_panel(shape) ? batch_limit : 8u;
}
using NextPanel = std::function<const fullk::Input*()>;
using ScanBatch = std::function<std::vector<int>(std::uint32_t, const NextPanel&)>;

enum class Stage { before_prepare, after_prepare, before_compute, after_compute,
                   before_proof, after_proof, after_verify };
using Checkpoint = std::function<void(Stage, const Ticket&)>;

enum class Status { found, miss, cancelled, error };
const char* status_name(Status status) noexcept;

// Published only after the real Rust verifier accepts this raw PlainProof.
// Gzip, if negotiated, belongs to the transport; this raw proof is preserved.
struct Share {
    Ticket ticket;
    proof::Tile tile{-1, -1};
    pearl::Digest hash{};
    std::string proof_b64;
};

struct Result {
    Status status = Status::error;
    Ticket ticket;
    std::shared_ptr<const Share> share;
    std::size_t tiles_scanned = 0;
    std::string error;

private:
    // A caller cannot turn an error, mutated proof or foreign object into a
    // verified share merely by assigning public result fields.
    std::shared_ptr<const Share> verified_share_;
    friend class Coordinator;
};

using Sink = std::function<bool(const Share&)>;

class ProofWorker;

class Coordinator {
public:
    // Exact duplicates retain their ticket. All Job fields participate in
    // equality. Invalid jobs throw without invalidating the current one.
    Ticket publish(Job job);
    // Restore only the consumed prefix of a freshly published generation.
    // The caller must have independently matched the durable job/seed plan to
    // a new authorized notify. No saved proof or submission permission is
    // restored. This is single-use even when next_attempt is zero.
    void restore_progress(const Ticket& ticket, const Seed& root_seed,
                          std::uint32_t next_attempt);
    // True when attempts 0..63 of this ticket are consumed and none is running.
    bool series_complete(const Ticket& ticket) const;
    // Keep the same job ticket and start attempts 0..63 with a new root seed.
    // Legal only after series_complete. Does not restore a saved proof.
    void open_series(const Ticket& ticket);
    void invalidate();
    // An old connection's late disconnect must not cancel a newer connection.
    bool disconnect(std::uint64_t connection);
    bool current(const Ticket& ticket) const;
    bool cancelled(const Ticket& ticket) const { return !current(ticket); }

    // Compatibility entry for attempt0; it consumes that attempt once.
    // Compute must finish using its input
    // before returning: a CUDA callback owns/synchronizes its buffers even if
    // the captured ticket becomes stale. No stage is forcefully preempted.
    // A Compute exception remains an error even after concurrent invalidation;
    // a damaged CUDA worker must not be reused as if it had only been cancelled.
    // A found tile's 32 transcript words are independently checked on CPU.
    // Replacement cancels a stale hit, but cannot clear an error during
    // the tile check, proof construction or verification of that hit.
    // A miss does not establish correctness of all the backend's other tiles.
    // defer_a_noise asks the backend to scan the jackpot. A reported miss
    // returns before the transcript-size check. A reported hit still requires
    // either the full transcript or, for a deferred backend, the complete
    // selected tile. In both cases evaluate_tile must meet the target.
    Result run_one(const Ticket& ticket, const Seed& seed, const Compute& compute,
                   const Checkpoint& checkpoint = {});

    // Sequential, single-use indices 0..63 in one generation, with a root seed
    // pinned by the first attempt. No concurrent arithmetic attempts per job.
    // Signal A retains earlier row mutations; reconstruction is deterministic.
    // Both errors and cancellations consume a claimed index. Returning false
    // from allow_launch cancels the attempt. An exception from allow_launch
    // remains an error even if the job was replaced during the check.
    Result run_attempt(const Ticket& job_ticket, const Seed& root_seed, std::uint32_t index,
                       const Compute& compute, const Checkpoint& checkpoint = {},
                       bool defer_a_noise = false,
                       const std::function<bool()>& allow_launch = {});

    // Same coordinator, lifetime and single-use claim. Only the private
    // proof stages move. Checkpoints and admission remain on the issuer.
    Result run_with_worker(const Ticket&, const Seed&, std::uint32_t, const Compute&,
                           const Checkpoint&, bool, const std::function<bool()>&, ProofWorker*,
                           const std::function<void()>& prepare_control = {});

    // A single, pre-reserved prefix of a series. Misses require no further
    // work. Rebuild and independently check every reported hit before commit.
    // If supplied, ready receives a completed prefix in order, outside
    // the coordinator mutex. Exceptions from this sink propagate. Never
    // re-publish that prefix when draining the remaining returned entries.
    std::vector<Result> run_batch(const Ticket& ticket, const Seed& seed, std::uint32_t first,
                                  std::uint32_t count, const ScanBatch& scan, const Compute& compute,
                                  const std::function<bool()>& allow_launch,
                                  const std::function<void(const Result&)>& ready = {});

    // A local handoff, not a pool acknowledgement. The bounded sink executes
    // under the publication mutex and must not reenter this Coordinator.
    // At most one sink invocation per attempt, including a failed/throwing sink.
    // Exceptions propagate after the ticket is consumed. Stale, forged and
    // repeated results return false without calling the sink.
    bool commit(const Result& result, const Sink& sink);

private:
    bool claim_locked(const Ticket& ticket, const Seed& seed, std::uint32_t index,
                      std::uint32_t count);
    Result evaluate_claimed(const Ticket& ticket, const Compute& compute, const Checkpoint& checkpoint,
                            bool defer_a_noise, const std::function<bool()>& allow_launch,
                            ProofWorker* worker = nullptr,
                            const std::function<void()>& prepare_control = {});
    bool current_locked(const Ticket& ticket) const;
    void advance_locked();
    mutable std::mutex mutex_;
    std::uint64_t generation_ = 0;
    std::shared_ptr<const Job> job_;
    std::uint64_t committed_ = 0;
    std::optional<Seed> root_seed_;
    std::uint32_t next_attempt_ = 0;
    bool running_ = false;
};

} // namespace neuro::host
