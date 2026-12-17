// SPDX-License-Identifier: MIT
#pragma once

#include "neuro/miner_ledger.hpp"
#include "neuro/pool_session.hpp"

#include <atomic>
#include <cstdint>
#include <mutex>
#include <string>
#include <string_view>

namespace neuro::host {

struct EngineOptions {
    fullk::Shape shape{1024, 1024};
    int max_attempts = 0; // 0 runs until stop
    int recv_timeout_ms = 50;
    int authorize_timeout_ms = 5000;
    int reconnect_min_ms = 1000;
    int reconnect_max_ms = 30000;
    int result_queue_cap = 2;
    bool defer_a_noise = false;
    std::string pool_host;
    std::string wallet;
    std::string worker;
    std::string password = "x";
    std::string agent = "neuro-miner";
};

struct EngineStats {
    std::atomic<std::uint64_t> attempts{0};
    std::atomic<std::uint64_t> misses{0};
    std::atomic<std::uint64_t> found{0};
    std::atomic<std::uint64_t> accepted{0};
    std::atomic<std::uint64_t> rejected{0};
    std::atomic<std::uint64_t> stale{0};
    std::atomic<std::uint64_t> unknown{0};
    std::atomic<std::uint64_t> connections{0};
    std::atomic<std::uint64_t> submits{0};
    std::atomic<std::uint64_t> tiles{0};
    std::atomic<std::uint64_t> duplicates{0};
    std::atomic<std::uint64_t> jobs{0};
    std::mutex text_mu;
    std::string job_id;
    std::string phase;
    std::string last_error;
};

// One compute thread and one network thread. Compute does not wait for the
// previous share response. A full result queue is the only backpressure.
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
// proof_wire_payload once. hs is the unmeasured value 0.
std::string submit_message(int id, std::string_view job_id, std::string_view plain_proof_b64,
                           bool gzip);

} // namespace neuro::host
