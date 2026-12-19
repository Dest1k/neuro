// SPDX-License-Identifier: MIT
// Test-only, one synthetic job and one live series. Never advance the writer.
thread_local bool predict_next = false;
thread_local unsigned matches = 0, fallbacks = 0;

static std::unique_ptr<StageFile> forecast(State copy, const std::filesystem::path& path) {
    require(copy.jobs.size() == 1 && copy.open.size() == 1 && copy.pages.empty(), "test scope");
    auto& series = copy.open.front();
    auto& job = copy.jobs.front();
    require(series.fingerprint == job.fingerprint && job.next_series < copy.next_id &&
            copy.next_id < std::numeric_limits<std::uint64_t>::max(), "test counter");
    series.id = copy.next_id++;
    series.job_series = job.next_series++;
    series.seed = derive_seed(copy.root, series.fingerprint, series.job_series);
    for (auto& a : series.attempts) {
        a = {};
        a.reserved = true;
        a.outcome = AttemptOutcome::running;
    }
    return std::make_unique<StageFile>(path, encode_record(header_body(copy)));
}

#include "cases.inc"
void exercise_stage(const std::filesystem::path& root) { check_stage(root); }
