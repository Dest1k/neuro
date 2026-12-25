// SPDX-License-Identifier: MIT
#pragma once

#include <atomic>
#include <chrono>
#include <cstdint>
#include <filesystem>
#include <iosfwd>
#include <memory>
#include <string>
#include <string_view>
#if defined(NEURO_DECODE_ONCE) && NEURO_DECODE_ONCE
#include <exception>
#endif

namespace neuro::host {

#if defined(NEURO_DECODE_ONCE) && NEURO_DECODE_ONCE
// Only before the controlled callback has begun. Never hide backend errors.
struct PulseCancelled final : std::exception {
    const char* what() const noexcept override { return "decode pulse revoked before callback"; }
};
#endif

// Console and compute threads share one stream when drain events are enabled.
bool write_progress_line(std::ostream& out, const std::string& line);
bool write_progress_sample(std::ostream& out, const std::atomic<std::uint64_t>& tiles,
                           const std::atomic<int>& duty);

// One admission controller per independent device worker. A missing, malformed
// or stale permit blocks launches. Only an explicit opt-in reclaims memory.
struct Grant {
    int permille = -1; // -1 lost signal, 0 pause, 1..1000 wall-time duty
    bool release = true;
};

class Heartbeat {
public:
    std::int64_t expiry_ms() const noexcept { return expires; }
    std::int64_t sequence() const noexcept { return last_seq; }
    Grant accept(std::string_view frame, std::int64_t now_ms, std::int64_t steady_ms);
private:
    std::int64_t last_stamp = 0, last_seq = 0, expires = 0;
    Grant last;
};

// One synchronous attempt at a time. A new partial grant changes the
// remaining wait without crediting idle time as a future work burst.
class DutyTimer {
    using Clock = std::chrono::steady_clock;
    Clock::time_point deadline{};
    int rate = 0;
public:
    void finish(Clock::time_point now, Clock::duration elapsed, int permille);
    void update(Clock::time_point now, int permille);
    Clock::time_point next() const noexcept { return deadline; }
};

class PermitPipe;

class InferenceGate {
    using Clock = std::chrono::steady_clock;
public:
    using Reclaim = void (*)();
    InferenceGate(std::filesystem::path path, std::atomic<int>& status, Reclaim reclaim = nullptr,
                  std::ostream* drain_events = nullptr, int pipe_fd = -1,
                  const std::atomic<std::uint64_t>* tiles = nullptr, std::string generation = {});
    ~InferenceGate();
    InferenceGate(const InferenceGate&) = delete;
    InferenceGate& operator=(const InferenceGate&) = delete;
    // Compute thread only. No pool, queue or ledger lock during a wait.
    bool wait(const std::atomic<bool>& stop);
#if defined(NEURO_DECODE_ONCE) && NEURO_DECODE_ONCE
    // CPU panel only. Neither method admits compute or owns a ComputeLease.
    bool warm_hold();
    bool signal_prepared();
#endif
    bool permitted();
    // Force a refresh once after a durable rollover without stamping admission.
    bool permitted(bool force_refresh);
    // Final admission after CPU preparation, then synchronous callback entry.
    bool admit_prepared(std::int64_t* read_ns = nullptr);
    Clock::time_point begin_compute();
    // Keep heartbeat expiry, displayed duty and opt-in reclamation live
    // while no launch is being considered, including during a manual pause.
    void service_control();
    void enable_proof_service();
    void abort_proof();
    // Called by the issuer after the compute lease ended, while a proof
    // stage is outstanding. No acceptance, drain event or new launch here.
    void service_proof();
    // A pipe write cannot wake the job/queue condition variable. Keep its
    // existing timeout in modes without drain reporting.
    Clock::time_point control_deadline(Clock::time_point fallback) const noexcept {
        return events && poll < fallback ? poll : fallback;
    }
    // Charge only the synchronous arithmetic call. Queue and checkpoint
    // delays must not become device usage at the next partial grant.
    // Return the exact completion used by NDRAIN1, on the same host clock.
    Clock::time_point finish(Clock::time_point compute_start);
    // Called after the coordinator has ruled out backend and result errors.
    bool reports_drains() const noexcept { return events != nullptr; }
    void confirm_attempt(bool check_hold = false);
private:
    const std::filesystem::path path;
    std::unique_ptr<PermitPipe> pipe;
    std::atomic<int>& status;
    const Reclaim reclaim;
    std::ostream* const events;
    const std::atomic<std::uint64_t>* const drain_tiles;
    const std::string worker_generation;
    std::int64_t pending_resume = 0;
    struct Timing {
        std::int64_t admitted = 0, submit = 0, done = 0;
    } current, last;
    Heartbeat heartbeat;
    std::string held_frame;
    std::int64_t held_seen = 0;
    bool closure_reported = false, proof_mode = false, lost_pending = false;
    void report_closure();
    Grant grant;
    bool released = false;
    Clock::time_point poll{};
    DutyTimer pacing;
#ifdef _WIN32
    void* timer = nullptr;
#endif
    void refresh(Clock::time_point now, std::int64_t* read_ns = nullptr);
    void rest(Clock::duration duration);
};

} // namespace neuro::host
