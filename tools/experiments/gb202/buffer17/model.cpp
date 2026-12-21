// SPDX-License-Identifier: MIT
// CPU-only fault injection. Never part of the device target.
#include "timing.hpp"
#include "neuro/compute_suspend.hpp"
#include <atomic>
#include <cstdlib>
#include <string_view>

namespace y16 {
namespace {
std::atomic<bool> full{false}, released{false};
bool fault(std::string_view key) noexcept {
    const char* text = std::getenv("BUFFER17_FAULT");
    return text && key == text;
}
void release() noexcept {
    released = true;
    if (!fault("leak")) full = false;
}
}
void init() { set_compute_release_hook(release); }
void reclaim() { require(!fault("reclaim"), "reclaim failed"); }
bool outstanding() {
    static unsigned calls = 0;
    ++calls;
    return !fault("ready") && !(calls == 2 && fault("ready2"));
}
void check_kept() { require(!released && !fault("retain"), "unexpected release"); }
void check_release() { require(released && !fault("hook"), "release failed"); }
Snapshot snapshot() {
    return {released && fault("context") ? 8u : 7u, 3,
            (full || fault("flat")) ? 5ULL << 30 : 6ULL << 30, 8ULL << 30, full};
}
std::vector<int> scan(std::uint32_t count, const NextPanel& next) {
    ComputeLease nested;
    std::vector<int> result;
    for (unsigned i = 0; i < count; ++i) {
        if (!next()) {
            require(!fault("sync"), "drain failed");
            break;
        }
        // The scanner asks for the first panel before ensuring residency.
        if (!full.exchange(true) && recording) {
            recording->device_allocs = fault("alloc") ? 6 : 7;
            recording->host_allocs = 1;
        }
        result.push_back(-1);
    }
    return result;
}
} // namespace y16
