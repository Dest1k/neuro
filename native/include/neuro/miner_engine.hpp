// SPDX-License-Identifier: MIT
#pragma once

#include "neuro/miner_ledger.hpp"
#include "neuro/pool_session.hpp"

#include <atomic>
#include <cstdint>
#include <functional>
#include <mutex>
#include <string>
#include <string_view>
#include <vector>

namespace neuro::host {

class InferenceGate;
struct AttemptProfile;

struct EngineOptions {
    InferenceGate* gate = nullptr;
    fullk::Shape shape{1024, 1024};
    int max_attempts = 0; // 0 runs until stop
    int recv_timeout_ms = 50;
    int authorize_timeout_ms = 5000;
    int reconnect_min_ms = 1000;
    int reconnect_max_ms = 30000;
    int result_queue_cap = 2;
    bool defer_a_noise = false;
    bool reserve_group = false;
    std::string pool_host;
    std::string wallet;
    std::string worker;
    std::string password = "x";
    std::string agent = "neuro-miner";
    int first_job_timeout_ms = 30000;
    int ack_timeout_ms = 15000;
    // Standalone CUDA only. The queue must have room for every possible
    // find before a batch may reserve those attempts.
    // The optional last callback may run once on this thread after all
    // panels have been enqueued and before the device result is ready.
    std::function<std::vector<int>(std::uint32_t, const NextPanel&,
                                   const std::function<void()>&)> scan_batch;
    AttemptProfile* timing = nullptr;
    bool proof_worker = false; // opt-in, private control pipe and drain reporting only
    // Optional per-call scan_batch bound. Zero keeps the normal queue,
    // series and max_attempts bounds; a larger value never raises them.
    std::uint32_t scan_batch_limit = 0;
    // Optional observation of one scan_batch transfer. requested is the count
    // passed to that call; delivered is how many non-null panels its next()
    // returned, including a partial transfer before cancellation or error.
    // Called after run_batch on the compute thread. Never infer GPU completion
    // from this count. A throwing observer invalidates the report only.
    std::function<void(std::uint32_t requested, std::uint32_t delivered)>
        scan_batch_issued;
};

struct EngineStats {
    std::atomic<int> inference_duty{-2}; // -2 standalone, -1 lost, 0 pause, 1..1000 paced
    std::atomic<std::uint64_t> attempts{0};
    std::atomic<std::uint64_t> misses{0};
    std::atomic<std::uint64_t> found{0};
    std::atomic<std::uint64_t> accepted{0};
    std::atomic<std::uint64_t> rejected{0};
    std::atomic<std::uint64_t> stale{0};     // Local discard after a verified find.
    std::atomic<std::uint64_t> cancelled{0}; // Superseded before completion.
    std::atomic<std::uint64_t> unknown{0};
    std::atomic<std::uint64_t> connections{0};
    std::atomic<std::uint64_t> submits{0};
    std::atomic<std::uint64_t> tiles{0};
    std::atomic<std::uint64_t> duplicates{0};
    std::atomic<std::uint64_t> jobs{0};
    std::atomic<std::uint64_t> unmatched_responses{0};
    std::atomic<std::uint64_t> errors{0};
    std::atomic<bool> batch_report_failed{false};
    std::atomic<bool> fatal{false};
    std::atomic<int> retry_ms{0};
    std::mutex text_mu;
    double difficulty = 0;
    std::string job_id;
    std::string phase;
    std::string last_error;
};

// One compute thread and one network thread. Compute does not wait for the
// previous share response. At a series boundary the network thread must
// commit any queued finds before the coordinator retires that series seed.
// Intent is durable before the first send byte. A lost response stays unknown
// and is not sent again. Duplicate publish of the same job keeps its ticket.
void run_miner(Coordinator& coordinator, MinerLedger& ledger, wire::PoolTransport& pool,
               const Compute& compute, const EngineOptions& options,
               std::atomic<bool>& stop, EngineStats& stats);

// Kryptex reads the worker from the wallet string as ACCOUNT.WORKER.
// A dot inside the account is not a worker. One CLI field login/worker is the
// account and the worker; it is split once and is never sent as login/worker.worker.
// A second slash, an empty side, or a different worker field is refused.
// Append ".worker" once when the host contains "kryptex" and that exact suffix
// is not already present. Any other host is unchanged. The worker field is
// still sent separately.
struct KryptexIdentity {
    std::string login;
    std::string worker;
};

KryptexIdentity kryptex_identity(std::string_view host, std::string_view wallet,
                                 std::string_view worker);
std::string kryptex_authorize_wallet(std::string_view host, std::string_view wallet,
                                     std::string_view worker);

// Donor mining.submit. plain_proof_b64 is the raw proof. gzip true applies
// proof_wire_payload once. Use zero until a rate can be measured.
std::string submit_message(int id, std::string_view job_id, std::string_view plain_proof_b64,
                           bool gzip, std::uint64_t hashes_per_second = 0);

} // namespace neuro::host
