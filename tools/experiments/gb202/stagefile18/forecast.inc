// SPDX-License-Identifier: MIT
// Only forecasts from fully grouped, single-series reservations.
#if defined(STAGEWORKER29)
static_assert(STAGEWORKER29 == 0 || STAGEWORKER29 == 1, "invalid journal mode");
static constexpr bool predict_next = STAGEWORKER29 != 0;
#elif defined(STAGEENGINE27)
// The compute and network threads share a single ledger. Its lock protects
// all counter updates. The harness reads them after join.
bool predict_next = false;
#ifdef STAGEFLOW31
bool defer_next = false;
unsigned claim_starts = 0, miss_starts = 0;
#endif
unsigned matches = 0, fallbacks = 0;
#else
thread_local bool predict_next = false;
thread_local unsigned matches = 0, fallbacks = 0;
#endif

#ifdef STAGEDEFER30
// One ledger in the probe. Read these only after the worker threads join.
unsigned forecast_count = 0;
std::int64_t second_created = 0;
#endif

// Predict one new series after the selected group finishes with all misses.
// Only the owner's byte-for-byte comparison permits publication.
static std::unique_ptr<StageFile> forecast(State copy, const std::filesystem::path& path,
                                           std::uint64_t group) {
    if (!group || !copy.pages.empty()) return nullptr;

    std::size_t target_index = copy.open.size();
    for (std::size_t i = 0; i < copy.open.size(); ++i) {
        if (copy.open[i].id != group) continue;
        if (target_index != copy.open.size()) return nullptr;  // ambiguous group
        target_index = i;
    }
    if (target_index == copy.open.size()) return nullptr;

    const Hash fingerprint = copy.open[target_index].fingerprint;

    std::size_t progress_index = copy.jobs.size();
    for (std::size_t i = 0; i < copy.jobs.size(); ++i) {
        if (copy.jobs[i].fingerprint != fingerprint) continue;
        if (progress_index != copy.jobs.size()) return nullptr;  // ambiguous counter
        progress_index = i;
    }
    if (progress_index == copy.jobs.size()) return nullptr;

    // rewrite() already dropped settled series. A sibling may still have
    // a find or an unanswered send even when no computation is running.
    for (std::size_t i = 0; i < copy.open.size(); ++i)
        if (i != target_index && copy.open[i].fingerprint == fingerprint) return nullptr;

    auto& progress = copy.jobs[progress_index];
    if (progress.next_series >= copy.next_id ||
        copy.next_id >= std::numeric_limits<std::uint64_t>::max()) return nullptr;

    Series next;
    next.job_id = std::move(copy.open[target_index].job_id);
    copy.open.erase(copy.open.begin() + target_index);
    next.id = copy.next_id++;
    next.job_series = progress.next_series++;
    next.fingerprint = fingerprint;
    next.seed = derive_seed(copy.root, fingerprint, next.job_series);
    for (auto& attempt : next.attempts) {
        attempt.reserved = true;
        attempt.outcome = AttemptOutcome::running;
    }
    copy.open.push_back(std::move(next));
    auto file = std::make_unique<StageFile>(path, encode_record(header_body(copy)));
#ifdef STAGEDEFER30
    if (++forecast_count == 2)
        second_created = std::chrono::duration_cast<std::chrono::nanoseconds>(
            std::chrono::steady_clock::now().time_since_epoch()).count();
#endif
    return file;
}

#ifndef STAGEWORKER29
#include "cases.inc"
void exercise_stage(const std::filesystem::path& root) { check_stage(root); }
#endif
