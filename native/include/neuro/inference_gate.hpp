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
// or stale permit always blocks launches and asks CUDA to return its buffers.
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
    void finish();
private:
    using Clock = std::chrono::steady_clock;
    const std::filesystem::path path;
    std::atomic<int>& status;
    const Reclaim reclaim;
    Heartbeat heartbeat;
    Grant grant;
    bool released = false;
    Clock::time_point poll{}, started{}, next{};
#ifdef _WIN32
    void* timer = nullptr;
#endif
    void refresh(Clock::time_point now);
    void rest(Clock::duration duration);
};

} // namespace neuro::host
