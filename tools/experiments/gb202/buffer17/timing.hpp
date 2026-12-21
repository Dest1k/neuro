// SPDX-License-Identifier: MIT
#pragma once
#include "../yield16/backend.hpp"
#include <chrono>

namespace y16 {
using Tick = std::uint64_t;
inline Tick now() noexcept {
    return std::chrono::duration_cast<std::chrono::nanoseconds>(
        std::chrono::steady_clock::now().time_since_epoch()).count();
}

// Scoped to the scanner thread, from entry to return of the first resumed scan.
// No clock calls on allocations outside the observed pair, no new device waits.
struct Allocations {
    unsigned device_allocs{}, host_allocs{};
    Tick device_alloc_ns{}, host_alloc_ns{}, upload_ns{}, upload_bytes{};
};
inline thread_local Allocations* recording = nullptr;
struct MeasureAllocations {
    explicit MeasureAllocations(Allocations& a) {
        require(!recording, "nested allocation measurement");
        recording = &a;
    }
    MeasureAllocations(const MeasureAllocations&) = delete;
    MeasureAllocations& operator=(const MeasureAllocations&) = delete;
    ~MeasureAllocations() { recording = nullptr; }
};
void check_kept();
} // namespace y16
