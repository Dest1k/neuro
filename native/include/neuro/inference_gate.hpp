// SPDX-License-Identifier: MIT
#pragma once

#include <atomic>
#include <chrono>
#include <cstdint>
#include <filesystem>
#include <string>
#include <string_view>

namespace neuro::host {

// One admission controller per independent device worker. A missing, malformed
// or stale permit blocks launches. Only an explicit opt-in reclaims memory.
struct Grant {
    int permille = -1; // -1 lost signal, 0 pause, 1..1000 wall-time duty
    bool release = true;
};

class Heartbeat {
public:
    std::int64_t expiry_ms() const noexcept { return expires; }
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

class InferenceGate {
public:
    using Reclaim = void (*)();
    InferenceGate(std::filesystem::path path, std::atomic<int>& status, Reclaim reclaim = nullptr);
    ~InferenceGate();
    InferenceGate(const InferenceGate&) = delete;
    InferenceGate& operator=(const InferenceGate&) = delete;
    // Compute thread only. No pool, queue or ledger lock during a wait.
    bool wait(const std::atomic<bool>& stop);
    bool permitted();
    // Charge only the synchronous arithmetic call. Queue and checkpoint
    // delays must not become device usage at the next partial grant.
    void finish(std::chrono::steady_clock::time_point compute_start);
private:
    using Clock = std::chrono::steady_clock;
    const std::filesystem::path path;
    std::atomic<int>& status;
    const Reclaim reclaim;
    Heartbeat heartbeat;
    Grant grant;
    bool released = false;
    Clock::time_point poll{};
    DutyTimer pacing;
#ifdef _WIN32
    void* timer = nullptr;
#endif
    void refresh(Clock::time_point now);
    void rest(Clock::duration duration);
};

} // namespace neuro::host
