// SPDX-License-Identifier: MIT
#ifndef PROFILE212_STAGE_PROBE_HPP
#define PROFILE212_STAGE_PROBE_HPP

#include <chrono>
#include <cstdint>
#include <limits>

namespace profile212 {

struct Bin {
    std::uint64_t calls = 0;
    std::uint64_t total_ns = 0;
    std::uint64_t max_ns = 0;
    bool overflow = false;

    void add(std::uint64_t ns) noexcept {
        constexpr auto max = std::numeric_limits<std::uint64_t>::max();
        if (calls == max) {
            overflow = true;
        } else {
            ++calls;
        }
        if (total_ns > max - ns) {
            total_ns = max;
            overflow = true;
        } else {
            total_ns += ns;
        }
        if (ns > max_ns) max_ns = ns;
    }
};

// One writer, read after it has been joined. Scope adds exactly one observation
// on destruction. It takes steady_clock host time around its lifetime, clamps a
// negative duration to zero, and performs no locking, allocation, or I/O.
class Scope {
public:
    explicit Scope(Bin& bin) noexcept
        : bin_(bin), start_(std::chrono::steady_clock::now()) {}

    Scope(const Scope&) = delete;
    Scope& operator=(const Scope&) = delete;
    Scope(Scope&&) = delete;
    Scope& operator=(Scope&&) = delete;

    ~Scope() noexcept {
        const auto elapsed = std::chrono::duration_cast<std::chrono::nanoseconds>(
            std::chrono::steady_clock::now() - start_).count();
        const auto ns = elapsed > 0 ? static_cast<std::uint64_t>(elapsed)
                                    : std::uint64_t{0};
        bin_.add(ns);
    }

private:
    Bin& bin_;
    std::chrono::steady_clock::time_point start_;
};

}  // namespace profile212

#endif  // PROFILE212_STAGE_PROBE_HPP
