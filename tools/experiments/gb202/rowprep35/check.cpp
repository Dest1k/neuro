// SPDX-License-Identifier: MIT
// Manual CPU experiment. No scheduler, ticket issuance, CUDA or pool calls.
#include "neuro/pearl_input.hpp"
#include "cp_noise.h"
#include <algorithm>
#include <array>
#include <chrono>
#include <cstdint>
#include <iostream>
#include <stdexcept>
#include <vector>

namespace neuro::pearl {
#include "row.inc"
}

namespace {
using namespace neuro::pearl;
using Clock = std::chrono::steady_clock;
using Buffer = std::vector<std::int8_t>;
constexpr int rows = 1536;
constexpr int width = neuro::fullk::inner;
constexpr int panel = rows * width;

void check(bool valid) {
    if (!valid) throw std::runtime_error("row forecast mismatch");
}

Request initial(int series) {
    Request r;
    r.shape = {rows, 5120};
    r.defer_a_noise = r.narrow_deferred = true;
    r.header.assign(header_bytes, 42);
    r.seed.assign(attempt_seed_bytes, 0);
    r.seed[0] = static_cast<std::uint8_t>(series);
    return r;
}

void invalidation(Buffer& scratch) {
    auto r = initial(0);
    RowForecast f;
    check(f.prepare(r, 7, 11, scratch));
    auto next = r;
    ++next.attempt_index;
    check(row_forecast_matches(f, next, 7, 11));
    check(!row_forecast_matches(f, r, 7, 11));
    check(!row_forecast_matches(f, next, 8, 11));
    check(!row_forecast_matches(f, next, 7, 12));
    auto reject = [&](Request candidate) {
        check(!row_forecast_matches(f, candidate, 7, 11));
    };
    auto bad = next; bad.seed.front() ^= 1; reject(bad);
    bad = next; bad.header.back() ^= 1; reject(bad);
    bad = next; bad.shape.cols = 6016; reject(bad);
    bad = next; ++bad.attempt_index; reject(bad);
    bad = next; bad.tile_rows = 16; reject(bad);
    bad = next; bad.tile_cols = 8; reject(bad);
    bad = next; bad.cert_version = 2; reject(bad);
    bad = next; bad.defer_a_noise = false; reject(bad);
    bad = next; bad.narrow_deferred = false; reject(bad);
    bad = next; bad.header.clear(); reject(bad);
    bad = next; bad.seed.clear(); reject(bad);
    scratch.pop_back();
    check(!f.prepare(r, 7, 11, scratch) && !row_forecast_matches(f, next, 7, 11));
    scratch.push_back(0);
    check(!f.prepare(r, 0, 11, scratch) && !f.valid);
    check(!f.prepare(r, 7, 0, scratch) && !f.valid);
    r.attempt_index = max_attempts - 1;
    check(!f.prepare(r, 7, 11, scratch) && !f.valid);
}

void sequence(int series, Buffer& scratch, Buffer& predicted) {
    auto r = initial(series);
    const auto ticket = static_cast<std::uint64_t>(series + 1);
    auto current = prepare_zero_b(r);
    const auto stamp = current.signal_stamp;
    check(stamp != 0 && current.signal_attempt == 0);
    copy_cached_signal(stamp, 0, predicted);
    Buffer before, after;
    RowForecast f;
    for (std::uint32_t i = 1; i < max_attempts; ++i) {
        if (series == 0) copy_cached_signal(stamp, i - 1, before);
        const auto start = Clock::now();
        check(f.prepare(r, stamp, ticket, scratch));
        const auto ready = Clock::now();
        if (series == 0) {
            copy_cached_signal(stamp, i - 1, after);
            check(before == after);
            if (i == 1) {
                auto hit = current;
                (void)materialize_proof_panel(hit, 0, 0);
                check(hit.signal_a == before);
            }
        }
        ++r.attempt_index;
        const auto apply = Clock::now();
        check(row_forecast_matches(f, r, stamp, ticket));
        auto target = predicted.begin() + f.row * width;
        std::copy(f.row_bytes.begin(), f.row_bytes.end(), target);
        const auto copied = Clock::now();
        auto actual = prepare_zero_b(r);
        const auto done = Clock::now();
        check(actual.signal_stamp == stamp && actual.signal_attempt == i &&
              actual.changed_row == f.row && actual.row_seed == f.row_seed &&
              actual.signal_a.size() == width &&
              std::equal(actual.signal_a.begin(), actual.signal_a.end(), target));
        if (series >= 4) {
            auto ns = [](auto d) {
                return std::chrono::duration_cast<std::chrono::nanoseconds>(d).count();
            };
            std::cout << series - 4 << ',' << i << ',' << ns(ready-start)
                      << ',' << ns(copied-apply) << ',' << ns(done-copied) << '\n';
        }
    }
    copy_cached_signal(stamp, max_attempts - 1, after);
    check(predicted == after);
}
} // namespace

int main() {
    Buffer scratch(panel, -1), predicted(panel);
    invalidation(scratch);
    std::cout << "series,attempt,forecast_ns,validate_copy_ns,reference_prepare_ns\n";
    for (int series = 0; series < 40; ++series) sequence(series, scratch, predicted);
    return std::cout.flush() ? 0 : 1;
}
