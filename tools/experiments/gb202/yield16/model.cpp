// SPDX-License-Identifier: MIT
// CPU-only fault injection. Never part of the device target.
#include "backend.hpp"
#include "neuro/compute_suspend.hpp"
#include <atomic>
#include <cstdlib>
#include <string_view>

namespace y16 {
namespace {
std::atomic<bool> full{false}, released{false};
bool fault(std::string_view key) noexcept {
    const char* text = std::getenv("YIELD16_FAULT");
    return text && key == text;
}
void release() noexcept {
    released = true;
    if (!fault("leak")) full = false;
}
}
void init() { set_compute_release_hook(release); }
void reclaim() { require(!fault("reclaim"), "reclaim failed"); }
bool outstanding() { return !fault("ready"); }
void check_release() { require(released && !fault("hook"), "release failed"); }
Snapshot snapshot() {
    return {released && fault("context") ? 8u : 7u, 3,
            (full || fault("flat")) ? 5ULL << 30 : 6ULL << 30, 8ULL << 30, full};
}
std::vector<int> scan(std::uint32_t count, const NextPanel& next) {
    ComputeLease nested;
    std::vector<int> result;
    full = true;
    for (unsigned i = 0; i < count; ++i) {
        if (!next()) {
            require(!fault("sync"), "drain failed");
            break;
        }
        result.push_back(-1);
    }
    return result;
}
} // namespace y16
