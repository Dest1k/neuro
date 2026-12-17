// SPDX-License-Identifier: MIT
#pragma once

#include <array>
#include <chrono>
#include <cstdint>
#include <ostream>
#include <vector>

namespace neuro::host {

// All marks are host times. Even an Async call can block the caller.
// No CUDA event or extra synchronization is needed to measure these spans.
struct HostSubmission {
    using Clock = std::chrono::steady_clock;
    enum Mark { panel, scan, copy, sync, done };
    std::array<Clock::time_point, done + 1> marks{};
    void mark(Mark i) { marks[i] = Clock::now(); }
};

// Single compute thread, read only after join. Timing lives outside the
// journal and the proof path. Keep timing sample cost out of plain attempts.
struct AttemptProfile {
    using Clock = std::chrono::steady_clock;
    enum Mark { start, granted, reserved, ready, submitted, completed, verified, finished, mark_count };
    struct Bucket {
        std::uint64_t count = 0;
        std::array<std::int64_t, mark_count - 1> ns{};
        std::array<double, 5> gpu_us{};
        std::int64_t read_ns = 0;
        std::array<std::int64_t, HostSubmission::done> issue_ns{};
        std::int64_t gap_ns = 0;
        std::uint64_t gaps = 0;
    };
    static constexpr std::uint64_t warmup = 256;
    static constexpr std::uint64_t stride = 61; // Coprime to the 64-attempt series.
    // Retain every verified hit, including warmup, up to the loopback
    // peer's limit. No file or console writes on the compute path.
    struct Hit {
        Clock::time_point done, before_proof, after_proof, after_verify;
        Clock::time_point ledger_begin, ledger_end, finish;
    };
    static constexpr std::size_t hit_limit = 2048;
    Hit pending{};
    std::vector<Hit> hits;
    bool overflow = false;
    std::array<Bucket, 8> groups{};
    std::array<Clock::time_point, mark_count> stamps{};
    std::array<double, 5> sample_us{};
    std::int64_t read_ns = 0;
    HostSubmission issue;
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
        read_ns = 0;
        issue = {};
        mark(reserved);
    }

    void record(bool hit) {
        mark(finished);
        if (hit) {
            pending.finish = stamps[finished];
            if (hits.size() < hit_limit) hits.push_back(pending);
            else overflow = true;
        }
        if (attempts++ < warmup) return;
        const int group = (sample ? 4 : 0) + (hit ? 2 : 0) + (rollover ? 1 : 0);
        auto& b = groups[group];
        ++b.count;
        for (std::size_t i = 0; i < b.ns.size(); ++i)
            b.ns[i] += std::chrono::duration_cast<std::chrono::nanoseconds>(
                stamps[i + 1] - stamps[i]).count();
        for (std::size_t i = 0; i < sample_us.size(); ++i)
            b.gpu_us[i] += sample_us[i];
        b.read_ns += read_ns;
        for (std::size_t i = 0; i < b.issue_ns.size(); ++i)
            b.issue_ns[i] += std::chrono::duration_cast<std::chrono::nanoseconds>(
                issue.marks[i + 1] - issue.marks[i]).count();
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
        for (const auto& h : hits) {
            out << "NHIT1";
            for (auto t : {h.done, h.before_proof, h.after_proof, h.after_verify,
                           h.ledger_begin, h.ledger_end, h.finish})
                out << ' ' << std::chrono::duration_cast<std::chrono::nanoseconds>(
                    t.time_since_epoch()).count();
            out << '\n';
        }
        if (overflow) out << "NHIT1 OVERFLOW\n";
        for (std::size_t i = 0; i < groups.size(); ++i) {
            const auto& b = groups[i];
            if (!b.count) continue;
            out << "NSTEP2 " << i << ' ' << b.count;
            for (const auto ns : b.ns) out << ' ' << ns;
            out << ' ' << b.gaps << ' ' << b.gap_ns;
            for (const auto us : b.gpu_us) out << ' ' << static_cast<std::int64_t>(us * 1000 + .5);
            out << ' ' << b.read_ns;
            for (const auto ns : b.issue_ns) out << ' ' << ns;
            out << '\n';
        }
    }
};

} // namespace neuro::host
