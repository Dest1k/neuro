// SPDX-License-Identifier: MIT
#pragma once
#include "stage_probe.hpp"
#include <cstdio>

#define PROFILE212_FIELDS(X) \
 X(loop) X(grant_wait) X(job_wait) X(claim) X(queue) X(permission) X(series) X(reserve) \
 X(run_batch) X(drain_finish) X(confirmation) X(settle) X(panel) X(receive) X(accept) \
 X(renew) X(poll) X(refresh) X(rewrite) X(file_sync) X(directory_sync) \
 X(prepare_zero_b) X(winner_replay) X(winner_compute) X(winner_build) X(winner_verify) \
 X(batch_resident) X(batch_stage_alloc) X(batch_clear) X(batch_enqueue) X(signal_upload) \
 X(noise_enqueue) X(bt_upload) X(fullk_enqueue) X(batch_tail_scan) X(batch_index_copy) \
 X(batch_sync) X(winner_index_sync) X(winner_download_sync)

namespace profile212 {
using Count = unsigned long long;
inline Count now() noexcept {
    return std::chrono::duration_cast<std::chrono::nanoseconds>(
        std::chrono::steady_clock::now().time_since_epoch()).count();
}
struct Stats {
#define DECLARE(name) Bin name;
    PROFILE212_FIELDS(DECLARE)
#undef DECLARE
    Count first = 0, last = 0, issued = 0, tiles = 0;
    void print() const noexcept {
        std::fprintf(stdout, "NPROF1 %llu %llu %llu %llu", first, last, issued, tiles);
#define EMIT(name) std::fprintf(stdout, " " #name "=%llu,%llu,%llu,%d", \
    Count(name.calls), Count(name.total_ns), Count(name.max_ns), int(name.overflow));
        PROFILE212_FIELDS(EMIT)
#undef EMIT
        std::fputc('\n', stdout);
    }
};
// Only the compute thread selects its destination. Other threads never touch
// the measured bins, even on journal paths shared with the network thread.
inline thread_local Stats scratch;
inline thread_local Stats* current = &scratch;
struct Window {
    Stats stats;
    Count anchor = 0;
    void begin(Count ns) noexcept {
        const bool include = anchor && ns >= anchor + 12000000000ULL &&
                             ns < anchor + 68000000000ULL;
        current = include ? &stats : &scratch;
        if (include && !stats.first) stats.first = ns;
    }
    void complete(Count panels, Count tiles) noexcept {
        if (!anchor && tiles) anchor = now();
        if (current == &stats) {
            stats.issued += panels;
            stats.tiles += tiles;
        }
    }
    void end(Count ns) noexcept {
        if (current == &stats) stats.last = ns;
        current = &scratch;
    }
};
struct Iteration {
    Window& window;
    explicit Iteration(Window& w) noexcept : window(w) { window.begin(now()); }
    ~Iteration() noexcept { window.end(now()); }
};
}  // namespace profile212
#define PROFILE212_SCOPE(name) ::profile212::Scope profile212_##name(::profile212::current->name)
