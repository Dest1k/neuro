// SPDX-License-Identifier: MIT
#pragma once

#include <array>
#include <chrono>
#include <cstdint>
#include <ostream>

namespace neuro::host {

// Single compute thread, read only after join. Timing lives outside the
// journal and the proof path. Keep timing sample cost out of plain attempts.
struct AttemptProfile {
    using Clock = std::chrono::steady_clock;
    enum Mark { start, granted, reserved, ready, submitted, completed, verified, finished, mark_count };
    struct Bucket {
        std::uint64_t count = 0;
        std::array<std::int64_t, mark_count - 1> ns{};
        std::array<double, 5> gpu_us{};
        std::int64_t gap_ns = 0;
        std::uint64_t gaps = 0;
    };
    static constexpr std::uint64_t warmup = 256;
    static constexpr std::uint64_t stride = 61; // Coprime to the 64-attempt series.
    std::array<Bucket, 8> groups{};
    std::array<Clock::time_point, mark_count> stamps{};
    std::array<double, 5> sample_us{};
    std::uint64_t attempts = 0;
    bool sample = false;
    bool rollover = false;
    int previous = -1;
    Clock::time_point previous_done{};

    void mark(Mark i) { stamps[i] = Clock::now(); }

    void begin(bool first_in_series) {
        sample = attempts >= warmup && (attempts - warmup) % stride == 0;
        rollover = first_in_series;
        sample_us = {};
        mark(reserved);
    }

    void record(bool hit) {
        mark(finished);
        if (attempts++ < warmup) return;
        const int group = (sample ? 4 : 0) + (hit ? 2 : 0) + (rollover ? 1 : 0);
        auto& b = groups[group];
        ++b.count;
        for (std::size_t i = 0; i < b.ns.size(); ++i)
            b.ns[i] += std::chrono::duration_cast<std::chrono::nanoseconds>(
                stamps[i + 1] - stamps[i]).count();
        for (std::size_t i = 0; i < sample_us.size(); ++i)
            b.gpu_us[i] += sample_us[i];
        if (previous != -1) {
            // Charge the gap through the next submission to the prior
            // result. A hit includes proof construction and verification.
            auto& prev = groups[previous];
            ++prev.gaps;
            prev.gap_ns += std::chrono::duration_cast<std::chrono::nanoseconds>(
                stamps[submitted] - previous_done).count();
        }
        previous = group;
        previous_done = stamps[completed];
    }

    void write(std::ostream& out) const {
        for (std::size_t i = 0; i < groups.size(); ++i) {
            const auto& b = groups[i];
            if (!b.count) continue;
            out << "NSTEP1 " << i << ' ' << b.count;
            for (const auto ns : b.ns) out << ' ' << ns;
            out << ' ' << b.gaps << ' ' << b.gap_ns;
            for (const auto us : b.gpu_us) out << ' ' << static_cast<std::int64_t>(us * 1000 + .5);
            out << '\n';
        }
    }
};

} // namespace neuro::host
