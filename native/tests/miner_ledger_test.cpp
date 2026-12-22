// SPDX-License-Identifier: MIT
#include "neuro/miner_ledger.hpp"

#include <array>
#include <chrono>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <iterator>
#include <set>
#include <stdexcept>
#include <string>

namespace {
namespace fs = std::filesystem;
using namespace neuro::host;
std::size_t checks = 0;

void require(bool value, const std::string& message) {
    if (!value) throw std::runtime_error(message);
    ++checks;
}
template<class F> void rejects(F&& action, const std::string& name) {
    try { action(); }
    catch (const std::exception&) { ++checks; return; }
    throw std::runtime_error(name + " was accepted");
}

struct TemporaryDirectory {
    fs::path root;
    TemporaryDirectory() {
        const auto now = std::chrono::high_resolution_clock::now().time_since_epoch().count();
        for (unsigned i = 0; i < 100; ++i) {
            auto path = fs::temp_directory_path() / ("neuro-miner-ledger-" + std::to_string(now) + "-" + std::to_string(i));
            if (fs::create_directory(path)) { root = std::move(path); return; }
        }
        throw std::runtime_error("cannot allocate temporary test directory");
    }
    ~TemporaryDirectory() { std::error_code error; fs::remove_all(root, error); }
};

Job job(const std::string& id = "job-a") {
    Job value;
    value.job_id = id;
    value.connection = 7;
    value.gzip = true;
    value.cert_version = 3;
    value.shape = {128, 128};
    value.target[2] = 8;
    for (std::size_t i = 0; i < value.header.size(); ++i)
        value.header[i] = static_cast<std::uint8_t>(i + 3);
    return value;
}

void continuation(const fs::path& path) {
    std::uint64_t series = 0;
    {
        MinerLedger ledger(path, "miner-test");
        require(ledger.next_connection() == 1, "first connection");
        const auto first = ledger.claim(job());
        series = first.series;
        require(first.index == 0, "first index");
        ledger.reserve_attempt(series, 0);
        ledger.finish(series, 0, AttemptOutcome::miss);
        const auto second = ledger.claim(job());
        require(second.series == series && second.index == 1, "second index stays on the series");
        ledger.reserve_attempt(series, 1);
    }
    MinerLedger again(path, "miner-test");
    const auto third = again.claim(job());
    require(third.series == series && third.index == 2, "restart continues after the spent prefix");
    rejects([&] { again.reserve_attempt(series, 1); }, "spent index");
}

void panel_identity(const fs::path& path, neuro::fullk::Shape left_shape, neuro::fullk::Shape right_shape) {
    auto a = job(), b = job();
    a.shape = left_shape;
    b.shape = right_shape;
    std::uint64_t first = 0, second = 0;
    {
        MinerLedger ledger(path, "miner-test");
        first = ledger.claim(a).series;
        ledger.reserve_attempt(first, 0);
        ledger.finish(first, 0, AttemptOutcome::miss);
        const auto next = ledger.claim(b);
        second = next.series;
        require(first != second && next.index == 0, "wide fields shared an attempt series");
        ledger.reserve_attempt(second, 0);
        ledger.finish(second, 0, AttemptOutcome::miss);
    }
    MinerLedger ledger(path, "miner-test");
    const auto left = ledger.claim(a), right = ledger.claim(b);
    require(left.series == first && right.series == second && left.index == 1 && right.index == 1,
            "shape-specific prefix lost on restart");
    a.shape.cols = 1152;
    rejects([&] { (void)ledger.claim(a); }, "unapproved ledger width");
}

void uncertain_is_not_resubmitted(const fs::path& path) {
    std::uint64_t series = 0;
    {
        MinerLedger ledger(path, "miner-test");
        require(ledger.next_connection() == 1, "connection");
        const auto plan = ledger.claim(job());
        series = plan.series;
        ledger.reserve_attempt(series, 0);
        ledger.finish(series, 0, AttemptOutcome::found);
        ledger.intent(series, 0, ledger.connection(), 2);
    }
    MinerLedger again(path, "miner-test");
    require(again.report_json().find("\"uncertain\":1") != std::string::npos, "reopen keeps the uncertain share");
    rejects([&] { again.response(series, 0, 1, 2, true); }, "uncertain response");
    const auto next = again.claim(job());
    require(next.series == series && next.index == 1, "uncertain index is not claimed again");
    again.reserve_attempt(series, 1);
    again.finish(series, 1, AttemptOutcome::found);
    again.next_connection();
    rejects([&] { again.intent(series, 1, 1, 3); }, "old connection cannot send");
}

void long_run_stays_bounded(const fs::path& path) {
    {
        MinerLedger ledger(path, "miner-test");
        std::uint64_t previous = 0;
        for (int series_index = 0; series_index < 65; ++series_index) {
            std::uint64_t series = 0;
            for (std::uint32_t index = 0; index < 64; ++index) {
                const auto plan = ledger.claim(job());
                require(plan.index == index, "series index");
                if (index == 0) {
                    require(plan.series != previous, "new series");
                    series = plan.series;
                    previous = series;
                } else {
                    require(plan.series == series, "same series");
                }
                ledger.reserve_attempt(plan.series, index);
                ledger.finish(plan.series, index, AttemptOutcome::miss);
            }
        }
        require(ledger.bytes() < 4ull * 1024ull * 1024ull, "ledger exceeded 4 MiB");
        require(ledger.frames() <= 32768, "frame cap");
        require(ledger.healthy(), "healthy after compact");
    }
    MinerLedger again(path, "miner-test");
    const auto plan = again.claim(job());
    require(plan.index == 0, "settled history opens the next series");
    require(again.bytes() < 4ull * 1024ull * 1024ull, "reopen stays under 4 MiB");
}

void grouped_writes(const fs::path& path, bool grouped, bool precover = false) {
    MinerLedger ledger(path, "miner-test");
    const auto plan = ledger.claim(job(), precover);
    // Every replacement creates a new file. Give the previous checkpoint an
    // old timestamp to count publications even on coarse-resolution volumes.
    const auto old = fs::last_write_time(path) - std::chrono::hours(24);
    std::size_t writes = 0;
    const auto observe = [&](const auto& operation) {
        fs::last_write_time(path, old);
        const auto mark = fs::last_write_time(path);
        operation();
        if (fs::last_write_time(path) != mark) ++writes;
    };
    for (std::uint32_t i = 0; i < 64; ++i) {
        const auto live = ledger.claim(job());
        require(live.series == plan.series && live.index == i, "reservation changed live prefix");
        observe([&] { ledger.reserve_attempt(plan.series, i, grouped); });
        observe([&] { ledger.finish(plan.series, i, AttemptOutcome::miss); });
    }
    require(writes == (grouped ? (precover ? 0u : 1u) : 128u), "unexpected number of checkpoint replacements");
    const auto next = ledger.claim(job());
    require(next.series != plan.series && next.index == 0 && next.seed != plan.seed, "group rollover");
}

bool same_plan(const MinerPlan& actual, const MinerPlan& expected, std::uint32_t index = 0) {
    return actual.series == expected.series && actual.seed == expected.seed && actual.index == index;
}

void misses(MinerLedger& ledger, std::uint64_t id, std::uint32_t begin, std::uint32_t end) {
    for (auto i = begin; i < end; ++i) {
        ledger.reserve_attempt(id, i, true);
        ledger.finish(id, i, AttemptOutcome::miss);
    }
}

std::string checkpoint(const fs::path& path) {
    std::ifstream input(path, std::ios::binary);
    std::string bytes{std::istreambuf_iterator<char>(input), std::istreambuf_iterator<char>()};
    require(!bytes.empty() && !input.bad() && bytes.size() == fs::file_size(path), "cannot read checkpoint");
    return bytes;
}

void expect_folded(const MinerLedger& ledger, std::uint64_t misses, std::uint64_t accepted,
                   std::uint64_t cancelled, std::uint64_t excluded) {
    const auto totals = ledger.folded();
    require(totals.misses == misses, "wrong folded miss count");
    require(totals.accepted == accepted, "wrong folded acceptance count");
    require(totals.cancelled == cancelled, "wrong folded cancellation count");
    require(totals.rejected + totals.discarded + totals.interrupted + totals.errors == excluded, "wrong folded exclusion count");
}

void folded_outcomes(const fs::path& path) {
    // Synthetic PAIR25 B2 shape. The open tail stays explicit until all 64 slots settle.
    MinerPlan tail{};
    {
        MinerLedger ledger(path, "miner-test");
        const auto epoch = ledger.next_connection();
        require(checkpoint(path).at(12) == 1, "empty totals changed the legacy header");
        for (int n = 0; n < 47; ++n) {
            const auto id = ledger.claim(job(), true, true).series;
            if (n == 35) {
                misses(ledger, id, 0, 21);
                ledger.reserve_attempt(id, 21, true);
                ledger.finish(id, 21, AttemptOutcome::cancelled);
                misses(ledger, id, 22, 64);
            } else {
                misses(ledger, id, 0, 64);
            }
        }
        expect_folded(ledger, 3007, 0, 1, 0);
        tail = ledger.claim(job(), true, true);
        misses(ledger, tail.series, 0, 38);
        ledger.reserve_attempt(tail.series, 38, true);
        ledger.finish(tail.series, 38, AttemptOutcome::cancelled);
        ledger.lose_connection(epoch);
        expect_folded(ledger, 3007, 0, 1, 0);
        require(checkpoint(path).at(12) == 4, "folded totals missing from checkpoint");
    }
    {
        MinerLedger ledger(path, "miner-test");
        require(same_plan(ledger.claim(job()), tail, 39), "lost explicit tail");
        rejects([&] { ledger.finish(tail.series, 38, AttemptOutcome::miss); }, "replacing cancellation");
        expect_folded(ledger, 3007, 0, 1, 0);
    }
    {
        MinerLedger ledger(path, "miner-test");
        expect_folded(ledger, 3007, 0, 1, 0);
        const auto epoch = ledger.next_connection();
        misses(ledger, tail.series, 39, 61);
        ledger.reserve_attempt(tail.series, 61);
        ledger.finish(tail.series, 61, AttemptOutcome::error);
        for (int i = 62; i < 64; ++i) {
            ledger.reserve_attempt(tail.series, i);
            ledger.finish(tail.series, i, AttemptOutcome::found);
            ledger.intent(tail.series, i, epoch, i);
            expect_folded(ledger, 3007, 0, 1, 0);
            ledger.response(tail.series, i, epoch, i, i == 63);
        }
        rejects([&] { ledger.finish(tail.series, 63, AttemptOutcome::miss); }, "finishing folded series");
        expect_folded(ledger, 3067, 1, 2, 2);
    }
    MinerLedger again(path, "miner-test");
    expect_folded(again, 3067, 1, 2, 2);
    require(again.folded().rejected == 1 && again.folded().errors == 1, "mixed rejection and error");
}

void fold_boundaries(const fs::path& dir) {
    const auto pending = dir / "uncertain-full";
    {
        MinerLedger ledger(pending, "miner-test");
        const auto connection = ledger.next_connection();
        const auto id = ledger.claim(job(), true).series;
        misses(ledger, id, 0, 63);
        ledger.reserve_attempt(id, 63, true);
        ledger.finish(id, 63, AttemptOutcome::found);
        ledger.intent(id, 63, connection, 1);
        ledger.lose_connection(connection);
        expect_folded(ledger, 0, 0, 0, 0);
    }
    {
        MinerLedger ledger(pending, "miner-test");
        expect_folded(ledger, 0, 0, 0, 0);
        require(ledger.report_json().find("\"uncertain\":1") != std::string::npos,
                "uncertain send was lost at series boundary");
    }
    const auto path = dir / "failed-fold";
    {
        MinerLedger ledger(path, "miner-test");
        const auto id = ledger.claim(job(), true).series;
        misses(ledger, id, 0, 63);
        ledger.reserve_attempt(id, 63, true);
        fs::create_directory(path.string() + ".next");
        rejects([&] { ledger.finish(id, 63, AttemptOutcome::cancelled); }, "broken fold publish");
        require(!ledger.healthy(), "failed checkpoint left a healthy writer");
        rejects([&] { (void)ledger.folded(); }, "poisoned folded count");
    }
    fs::remove(path.string() + ".next");
    {
        MinerLedger ledger(path, "miner-test");
        require(ledger.folded().interrupted == 64, "failed publish credited grouped work");
        const auto id = ledger.claim(job(), true).series;
        misses(ledger, id, 0, 63);
        ledger.reserve_attempt(id, 63, true);
        ledger.finish(id, 63, AttemptOutcome::found);
        ledger.finish(id, 63, AttemptOutcome::discarded);
        require(ledger.folded().discarded == 1 && ledger.folded().misses == 63,
                "discarded proof credited or lost");
    }
    auto data = checkpoint(path);
    require(data.at(12) == 4, "expected counted checkpoint");
    data.at(data.size() - 33) ^= 1;
    std::ofstream(path, std::ios::binary).write(data.data(), data.size());
    rejects([&] { MinerLedger ledger(path, "miner-test"); }, "changed folded count");
}

// Leave the final batch of the eighth series in flight, as the CUDA worker
// does between launching the scan and publishing any of its results.
MinerPlan window_tail(MinerLedger& ledger, bool opt_out = false) {
    for (int n = 0; n < 7; ++n) {
        const auto id = ledger.claim(job(), true, true).series;
        misses(ledger, id, 0, 32);
        for (std::uint32_t i = 32; i < 64; ++i) ledger.reserve_attempt(id, i, true);
        require(!ledger.extend_window(id), "extended an unexhausted window");
        for (std::uint32_t i = 32; i < 64; ++i) ledger.finish(id, i, AttemptOutcome::miss);
    }
    const auto plan = ledger.claim(job(), true, true);
    misses(ledger, plan.series, 0, 32);
    if (opt_out) require(same_plan(ledger.claim(job()), plan, 32), "opt-out changed the live prefix");
    for (std::uint32_t i = 32; i < 63; ++i) ledger.reserve_attempt(plan.series, i, true);
    require(!ledger.extend_window(plan.series), "extended before the last reservation");
    ledger.reserve_attempt(plan.series, 63, true);
    return plan;
}

void window_extension(const fs::path& path, const std::array<MinerPlan, 17>& expected) {
    const auto crash = fs::path(path.string() + ".crash");
    {
        MinerLedger ledger(path, "miner-test");
        const auto epoch = ledger.connection();
        const auto tail = window_tail(ledger);
        const auto before = checkpoint(path);
        require(same_plan(tail, expected[7]) && ledger.extend_window(tail.series),
                "eighth series did not extend its reservation");
        const auto extended = checkpoint(path);
        require(extended != before && !ledger.extend_window(tail.series) && checkpoint(path) == extended,
                "extension missing or published twice");
        // Simulate process loss before the very first finish. The current
        // series already belongs to both windows, so the next seed is #16.
        fs::copy_file(path, crash);
        MinerLedger image(crash, "miner-test");
        require(same_plan(image.claim(job()), expected[15]), "extension crash skipped the wrong seeds");
        for (std::uint32_t i = 32; i < 64; ++i) ledger.finish(tail.series, i, AttemptOutcome::miss);
        const auto next = ledger.claim(job(), true, true);
        require(same_plan(next, expected[8]) && checkpoint(path) == extended,
                "extended window did not roll over in memory");
        misses(ledger, next.series, 0, 7);
        ledger.lose_connection(epoch);
    }
    MinerLedger resumed(path, "miner-test");
    require(same_plan(resumed.claim(job()), expected[8], 7), "disconnect consumed the extended tail");
}

void window_extension_guards(const fs::path& path) {
    MinerLedger ledger(path, "miner-test");
    const auto epoch = ledger.next_connection();
    const auto tail = window_tail(ledger);
    require(ledger.extend_window(tail.series), "could not stage extension before proof");
    ledger.finish(tail.series, 32, AttemptOutcome::found);
    const auto copy = fs::path(path.string() + ".image");
    fs::copy_file(path, copy);
    {
        MinerLedger image(copy, "miner-test");
        require(image.claim(job()).series == 9, "proof retained speculative seeds");
    }
    ledger.intent(tail.series, 32, epoch, 2);
    for (std::uint32_t i = 33; i < 64; ++i) ledger.finish(tail.series, i, AttemptOutcome::miss);
    // ACK from #8 supersedes the new window just before #16 could extend it.
    const auto next = window_tail(ledger);
    require(next.series == 16, "proof advanced the live series counter");
    ledger.response(tail.series, 32, epoch, 2, true);
    const auto ack = checkpoint(path);
    require(!ledger.extend_window(next.series) && checkpoint(path) == ack, "extension replaced ACK");
    fs::copy_file(path, copy, fs::copy_options::overwrite_existing);
    MinerLedger image(copy, "miner-test");
    require(image.claim(job()).series == 17 && image.report_json().find("\"uncertain\":1") == std::string::npos,
            "ACK lost on restart after rejected extension");

    MinerLedger plain(path.string() + ".plain", "miner-test");
    const auto id = plain.claim(job(), true).series;
    misses(plain, id, 0, 32);
    for (std::uint32_t i = 32; i < 64; ++i) plain.reserve_attempt(id, i, true);
    require(!plain.extend_window(id), "single-series claim gained a window");
    MinerLedger late(path.string() + ".late", "miner-test");
    const auto settled = window_tail(late);
    for (std::uint32_t i = 32; i < 64; ++i) late.finish(settled.series, i, AttemptOutcome::miss);
    require(!late.extend_window(settled.series), "extended an already settled series");
    MinerLedger opted_out(path.string() + ".opt-out", "miner-test");
    const auto last = window_tail(opted_out, true);
    require(!opted_out.extend_window(last.series), "ordinary claim retained exhausted window eligibility");
}

void window_rollover(const fs::path& path) {
    // Fork the original root before the first claim. The single-series path
    // provides the exact seed sequence, including both crash destinations.
    const auto reference = fs::path(path.string() + ".reference");
    const auto clean = fs::path(path.string() + ".clean");
    const auto crash = fs::path(path.string() + ".crash");
    std::array<MinerPlan, 17> expected{};
    {
        MinerLedger ledger(path, "miner-test");
        const auto epoch = ledger.next_connection();
        fs::copy_file(path, reference);
        fs::copy_file(path, clean);
        MinerLedger baseline(reference, "miner-test");
        std::set<Seed> seeds;
        for (std::size_t n = 0; n < expected.size(); ++n) {
            const auto plan = baseline.claim(job(), true);
            require(plan.series == n + 1 && plan.index == 0 && seeds.insert(plan.seed).second,
                    "single-series seed sequence");
            expected[n] = plan;
            if (n == 0) {
                fs::copy_file(reference, crash);
                MinerLedger image(crash, "miner-test");
                require(image.claim(job()).series == 2, "default precover skipped more than one series");
            }
            misses(baseline, plan.series, 0, 64);
        }

        const auto extended = fs::path(path.string() + ".extended");
        fs::copy_file(path, extended);
        window_extension(extended, expected);
        require(same_plan(ledger.claim(job(), true, true), expected[0]), "first window seed");
        const auto raw = checkpoint(path);
        fs::last_write_time(path, fs::last_write_time(path) - std::chrono::hours(24));
        const auto mark = fs::last_write_time(path);
        for (std::size_t n = 0; n < 8; ++n) {
            const auto plan = ledger.claim(job(), true, true);
            require(same_plan(plan, expected[n]), "window skipped or reused a series");
            misses(ledger, plan.series, 0, 7);
            require(same_plan(ledger.claim(job(), true, true), plan, 7), "window changed live prefix");
            if (n == 3) {
                fs::copy_file(path, crash, fs::copy_options::overwrite_existing);
                MinerLedger image(crash, "miner-test");
                // Only the running series was recorded. Seven skipped seeds have no outcomes.
                expect_folded(image, 0, 0, 0, 64);
                require(same_plan(image.claim(job()), expected[8]), "mid-window crash lost reservation boundary");
                rejects([&] { image.reserve_attempt(plan.series, 7, true); }, "reusing crashed window");
            }
            misses(ledger, plan.series, 7, 64);
            require(checkpoint(path) == raw && fs::last_write_time(path) == mark,
                    "all-miss window replaced checkpoint");
        }
        const auto ninth = ledger.claim(job(), true, true);
        require(same_plan(ninth, expected[8]) && checkpoint(path) != raw, "ninth series did not renew window");
        ledger.reserve_attempt(ninth.series, 0, true);
        // This fork disconnects normally after rolling over inside the window.
        MinerLedger orderly(clean, "miner-test");
        for (std::size_t n = 0; n < 4; ++n)
            misses(orderly, orderly.claim(job(), true, true).series, 0, n == 3 ? 7 : 64);
        orderly.lose_connection(epoch);
    }
    MinerLedger restarted(path, "miner-test");
    expect_folded(restarted, 8 * 64, 0, 0, 64);
    require(same_plan(restarted.claim(job()), expected[16]), "crash after window rollover");
    MinerLedger resumed(clean, "miner-test");
    expect_folded(resumed, 3 * 64, 0, 0, 0);
    require(same_plan(resumed.claim(job()), expected[3], 7), "disconnect consumed unused window");
    misses(resumed, expected[3].series, 7, 64);
    expect_folded(resumed, 4 * 64, 0, 0, 0);
    require(same_plan(resumed.claim(job()), expected[4]), "disconnect advanced seed or series counter");
}

void window_transitions(const fs::path& path) {
    MinerLedger ledger(path, "miner-test");
    const auto epoch = ledger.next_connection();
    const auto copy = fs::path(path.string() + ".image");
    const auto inspect = [&](const auto& check) {
        fs::copy_file(path, copy, fs::copy_options::overwrite_existing);
        MinerLedger image(copy, "miner-test");
        check(image);
    };
    const auto first = ledger.claim(job(), true, true);
    misses(ledger, first.series, 0, 64);
    const auto hit = ledger.claim(job(), true, true);
    ledger.reserve_attempt(hit.series, 0, true);
    ledger.finish(hit.series, 0, AttemptOutcome::found);
    inspect([&](MinerLedger& image) {
        require(same_plan(image.claim(job()), hit, 1), "proof did not supersede window");
    });
    ledger.intent(hit.series, 0, epoch, 2);
    misses(ledger, hit.series, 1, 64);
    const auto pending = ledger.claim(job(), true, true);
    require(pending.series == hit.series + 1, "unresolved intent advanced live counters");
    ledger.reserve_attempt(pending.series, 0, true);
    inspect([&](MinerLedger& image) {
        require(image.claim(job()).series == pending.series + 8, "pending intent lost new window");
        require(image.report_json().find("\"uncertain\":1") != std::string::npos, "lost previous intent");
        rejects([&] { image.response(hit.series, 0, epoch, 2, true); }, "late ACK after window restart");
    });
    // The ACK for the previous series races the next batch's first attempt.
    ledger.response(hit.series, 0, epoch, 2, true);
    inspect([&](MinerLedger& image) {
        require(same_plan(image.claim(job()), pending, 1), "late ACK retained stale window");
        require(image.report_json().find("\"uncertain\":1") == std::string::npos, "ACK remained uncertain");
    });
    ledger.finish(pending.series, 0, AttemptOutcome::miss);
    ledger.reserve_attempt(pending.series, 1, true);
    inspect([&](MinerLedger& image) {
        require(image.claim(job()).series == pending.series + 1, "ACK did not refresh single-series tail");
    });
    ledger.finish(pending.series, 1, AttemptOutcome::found);
    ledger.intent(pending.series, 1, epoch, 3);
    misses(ledger, pending.series, 2, 64);
    const auto next = ledger.claim(job(), true, true);
    misses(ledger, next.series, 0, 3);
    ledger.uncertain(pending.series, 1);
    inspect([&](MinerLedger& image) {
        require(same_plan(image.claim(job()), next, 3), "unresolved response retained stale window");
        require(image.report_json().find("\"uncertain\":1") != std::string::npos, "lost uncertain intent");
    });
    misses(ledger, next.series, 3, 64);
    const auto active = ledger.claim(job(), true, true);
    misses(ledger, active.series, 0, 5);
    auto other = job();
    ++other.header[0]; // Same pool job id, different work.
    const auto switched = ledger.claim(other, true, true);
    require(switched.series == active.series + 1 && switched.seed != active.seed, "job reused window");
    inspect([&](MinerLedger& image) {
        require(same_plan(image.claim(job()), active, 5), "job switch lost previous prefix");
        require(image.claim(other).series == switched.series + 8, "window missing on changed job");
    });
    ledger.reserve_attempt(active.series, 5, true);
    inspect([&](MinerLedger& image) {
        require(same_plan(image.claim(other), switched), "resumed job retained other window");
        require(image.claim(job()).series == switched.series + 1, "resumed job relied on stale coverage");
    });
}

void window_identity(const fs::path& path) {
    MinerLedger ledger(path, "miner-test");
    const auto copy = fs::path(path.string() + ".image");
    auto other = job();
    ++other.header[0];
    // Both fingerprints are hot with matching next seed counters. Only
    // checking the counters would incorrectly let B consume A's window.
    misses(ledger, ledger.claim(other, true, true).series, 0, 64);
    misses(ledger, ledger.claim(job(), true, true).series, 0, 64);
    const auto switched = ledger.claim(other, true, true);
    fs::copy_file(path, copy);
    {
        MinerLedger image(copy, "miner-test");
        require(image.claim(other).series == switched.series + 8, "window crossed fingerprints");
    }
    misses(ledger, switched.series, 0, 64);
    const auto single = ledger.claim(other, true);
    fs::copy_file(path, copy, fs::copy_options::overwrite_existing);
    MinerLedger image(copy, "miner-test");
    require(image.claim(other).series == single.series + 1, "window persisted after opt-out");
}

void precovered_before_launch(const fs::path& path, bool clean) {
    MinerPlan plan{};
    {
        MinerLedger ledger(path, "miner-test");
        const auto epoch = ledger.next_connection();
        // The network thread can disconnect between current(ticket)
        // and claim. A clean shutdown seals the actual prefix after join.
        ledger.lose_connection(epoch);
        plan = ledger.claim(job(), true);
        const auto unstarted = ledger.claim(job(), true);
        require(unstarted.series == plan.series && unstarted.index == 0,
                "claim advanced the live prefix before admission");
        if (clean) ledger.lose_connection(epoch);
    }
    MinerLedger again(path, "miner-test");
    const auto next = again.claim(job());
    require(next.index == 0 && (next.series == plan.series) == clean &&
            (next.seed == plan.seed) == clean, "wrong restart before first launch");
}

void group_restart(const fs::path& path, bool clean, bool precover = false) {
    MinerPlan plan{};
    {
        MinerLedger ledger(path, "miner-test");
        const auto epoch = ledger.next_connection();
        plan = ledger.claim(job(), precover);
        for (std::uint32_t i = 0; i < 7; ++i) {
            ledger.reserve_attempt(plan.series, i, true);
            ledger.finish(plan.series, i, AttemptOutcome::miss);
        }
        require(ledger.claim(job()).index == 7, "group changed the current search");
        rejects([&] { ledger.reserve_attempt(plan.series, 6, true); }, "duplicate in group");
        rejects([&] { ledger.reserve_attempt(plan.series, 8, true); }, "gap in group");
        if (clean) ledger.lose_connection(epoch);
        // Otherwise simulate process loss by reopening only the durable image.
    }
    MinerLedger again(path, "miner-test");
    const auto next = again.claim(job());
    if (clean)
        require(next.series == plan.series && next.seed == plan.seed && next.index == 7,
                "clean disconnect skipped unspent attempts");
    else
        require(next.series != plan.series && next.seed != plan.seed && next.index == 0,
                "crash reused reserved tail");
    rejects([&] { again.reserve_attempt(plan.series, 6, true); }, "spent attempt after group restart");
}

void group_transitions(const fs::path& path) {
    MinerLedger ledger(path, "miner-test");
    const auto epoch = ledger.next_connection();
    const auto plan = ledger.claim(job());
    const auto id = plan.series;
    const auto copy = fs::path(path.string() + ".image");
    const auto check_image = [&](std::uint32_t expected, int unknown) {
        fs::copy_file(path, copy, fs::copy_options::overwrite_existing);
        MinerLedger image(copy, "miner-test");
        const auto next = image.claim(job());
        require(next.series == id && next.seed == plan.seed && next.index == expected, "wrong durable prefix");
        require(image.report_json().find("\"uncertain\":" + std::to_string(unknown)) != std::string::npos,
                "wrong durable send status");
    };
    ledger.reserve_attempt(id, 0, true);
    ledger.finish(id, 0, AttemptOutcome::found);
    check_image(1, 0);
    ledger.reserve_attempt(id, 1, true);
    ledger.intent(id, 0, epoch, 2);
    check_image(2, 1);
    ledger.finish(id, 1, AttemptOutcome::miss);
    ledger.reserve_attempt(id, 2, true);
    ledger.response(id, 0, epoch, 2, true);
    check_image(3, 0);
    ledger.finish(id, 2, AttemptOutcome::miss);
    ledger.reserve_attempt(id, 3, true);
    // A previous ACK superseded the old group, so this reserve must again
    // cover the entire tail before the worker gets permission to compute.
    fs::copy_file(path, copy, fs::copy_options::overwrite_existing);
    {
        MinerLedger image(copy, "miner-test");
        require(image.claim(job()).series != id, "ACK left invalid reservation coverage");
    }
    ledger.finish(id, 3, AttemptOutcome::cancelled);
    check_image(4, 0);
    ledger.reserve_attempt(id, 4, true);
    ledger.finish(id, 4, AttemptOutcome::error);
    check_image(5, 0);
    ledger.reserve_attempt(id, 5, true);
    ledger.finish(id, 5, AttemptOutcome::found);
    ledger.reserve_attempt(id, 6, true);
    ledger.finish(id, 5, AttemptOutcome::discarded);
    check_image(7, 0);
    ledger.finish(id, 6, AttemptOutcome::found);
    ledger.intent(id, 6, epoch, 3);
    ledger.reserve_attempt(id, 7, true);
    ledger.uncertain(id, 6);
    check_image(8, 1);
    ledger.finish(id, 7, AttemptOutcome::found);
    ledger.intent(id, 7, epoch, 4);
    ledger.reserve_attempt(id, 8, true);
    ledger.finish(id, 8, AttemptOutcome::miss);
    ledger.lose_connection(epoch);
    check_image(9, 2);
    rejects([&] { ledger.response(id, 7, epoch, 4, false); }, "late ACK on closed group");
    ledger.reserve_attempt(id, 9, true);
    ledger.finish(id, 9, AttemptOutcome::miss);
    ledger.reserve_attempt(id, 10);
    check_image(11, 2);
}

void churn(const fs::path& path) {
    MinerPlan a{}, pending{}, completed{};
    {
        MinerLedger ledger(path, "miner-test");
        const auto connection = ledger.next_connection();
        a = ledger.claim(job());
        ledger.reserve_attempt(a.series, 0);
        ledger.finish(a.series, 0, AttemptOutcome::cancelled);
        pending = ledger.claim(job("pending"));
        ledger.reserve_attempt(pending.series, 0);
        ledger.finish(pending.series, 0, AttemptOutcome::found);
        ledger.intent(pending.series, 0, connection, 5);
        const auto ack = ledger.claim(job("ack"));
        ledger.reserve_attempt(ack.series, 0);
        ledger.finish(ack.series, 0, AttemptOutcome::found);
        ledger.intent(ack.series, 0, connection, 6);
        ledger.response(ack.series, 0, connection, 6, true);
        completed = ledger.claim(job("closed"));
        for (std::uint32_t i = 0; i < 64; ++i) {
            ledger.reserve_attempt(completed.series, i);
            ledger.finish(completed.series, i, AttemptOutcome::miss);
        }
        for (int i = 0; i < 1050; ++i) {
            const auto plan = ledger.claim(job("obsolete-" + std::to_string(i)));
            ledger.reserve_attempt(plan.series, 0);
            ledger.finish(plan.series, 0, AttemptOutcome::cancelled);
        }
        require(ledger.bytes() < 256 * 1024, "inactive jobs grew the hot checkpoint");
        expect_folded(ledger, 64, 0, 0, 0);
        require(ledger.report_json().find("\"uncertain\":1") != std::string::npos, "lost pending share");
        const auto next = ledger.claim(job());
        require(next.series == a.series && next.seed == a.seed && next.index == 1, "cold job after churn");
        ledger.reserve_attempt(a.series, 1);
        ledger.finish(a.series, 1, AttemptOutcome::miss);
    }
    {
        MinerLedger ledger(path, "miner-test");
        const auto next = ledger.claim(job());
        require(next.series == a.series && next.index == 2, "stale page overrode hot checkpoint");
        expect_folded(ledger, 64, 0, 0, 0);
        for (int i = 0; i < 80; ++i) (void)ledger.claim(job("empty-" + std::to_string(i)));
    }
    MinerLedger ledger(path, "miner-test");
    auto other_transport = job();
    other_transport.gzip = false;
    ++other_transport.connection;
    const auto next = ledger.claim(other_transport);
    require(next.series == a.series && next.seed == a.seed && next.index == 2, "cold restart prefix");
    rejects([&] { ledger.reserve_attempt(a.series, 1); }, "reusing archived prefix");
    ledger.reserve_attempt(a.series, 2);
    ledger.finish(a.series, 2, AttemptOutcome::found);
    rejects([&] { ledger.intent(a.series, 2, ledger.connection(), 6); }, "archived request id");
    ledger.finish(a.series, 2, AttemptOutcome::discarded);
    const auto resumed = ledger.claim(job("pending"));
    require(resumed.series == pending.series && resumed.index == 1, "lost uncertain prefix");
    rejects([&] { ledger.response(pending.series, 0, ledger.connection(), 5, true); }, "stale ACK");
    const auto fresh = ledger.claim(job("closed"));
    require(fresh.index == 0 && fresh.seed != completed.seed && fresh.series != completed.series,
            "completed archived series repeated");
    expect_folded(ledger, 64, 0, 0, 0);
}

void interrupted_spill(const fs::path& path) {
    const auto directory = fs::path(path.string() + ".cold");
    MinerPlan a{};
    {
        MinerLedger ledger(path, "miner-test");
        a = ledger.claim(job());
        ledger.reserve_attempt(a.series, 0);
        ledger.finish(a.series, 0, AttemptOutcome::cancelled);
        for (int i = 1; i < 8; ++i) (void)ledger.claim(job("fill-" + std::to_string(i)));
        // Block main publication after the inactive page has been written.
        fs::create_directory(path.string() + ".next");
        rejects([&] { ledger.claim(job("overflow")); }, "failed checkpoint replacement");
        require(!ledger.healthy(), "writer kept running after spill failure");
        require(!fs::is_empty(directory), "expected staged cold page");
    }
    fs::remove(path.string() + ".next");
    {
        MinerLedger ledger(path, "miner-test");
        const auto next = ledger.claim(job());
        require(next.series == a.series && next.seed == a.seed && next.index == 1, "interrupted spill");
        (void)ledger.claim(job("overflow"));
        require(checkpoint(path).at(12) == 2, "empty totals changed the legacy paged header");
        expect_folded(ledger, 0, 0, 0, 0);
    }
    const auto page = fs::directory_iterator(directory)->path();
    fs::rename(page, directory / "saved");
    rejects([&] { MinerLedger ledger(path, "miner-test"); }, "missing cold page");
    fs::rename(directory / "saved", page);
    { std::ofstream out(page, std::ios::binary | std::ios::app); out << "x"; }
    rejects([&] { MinerLedger ledger(path, "miner-test"); }, "corrupt cold page");
}

void large_legacy_checkpoint(const fs::path& path) {
    // Pinned attempts keep the original v1 layout, including above 1 MiB.
    {
        MinerLedger ledger(path, "miner-test");
        for (int i = 0; i < 840; ++i) {
            const auto plan = ledger.claim(job("live-" + std::to_string(i)));
            ledger.reserve_attempt(plan.series, 0);
        }
        require(ledger.bytes() > 1024 * 1024, "large v1 checkpoint not exercised");
    }
    MinerLedger ledger(path, "miner-test");
    require(ledger.claim(job("live-0")).index == 1 && ledger.claim(job("live-839")).index == 1,
            "large v1 checkpoint lost interrupted prefix");
}

void failures(const fs::path& dir) {
    const auto oversized = dir / "oversized.ledger";
    { std::ofstream file(oversized, std::ios::binary); file.seekp(4 * 1024 * 1024); file.put(0); }
    rejects([&] { MinerLedger ledger(oversized, "miner-test"); }, "oversized checkpoint");
    const auto empty = dir / "empty.ledger";
    { std::ofstream file(empty, std::ios::binary); file << ""; }
    rejects([&] { MinerLedger ledger(empty, "miner-test"); }, "empty ledger");
    const auto torn = dir / "torn.ledger";
    {
        MinerLedger ledger(torn, "miner-test");
        (void)ledger.claim(job());
    }
    {
        std::ofstream file(torn, std::ios::binary | std::ios::app);
        file << "xxxx";
    }
    rejects([&] { MinerLedger ledger(torn, "miner-test"); }, "torn tail");
    const auto locked = dir / "locked.ledger";
    MinerLedger first(locked, "miner-test");
    rejects([&] { MinerLedger second(locked, "miner-test"); }, "second writer");
    const auto scoped = dir / "scope.ledger";
    { MinerLedger ledger(scoped, "one"); }
    rejects([&] { MinerLedger ledger(scoped, "two"); }, "scope mismatch");
}

// An ordinary write erases speculative group coverage, but still includes
// every real reservation in the current group. Exercise the durable image
// before and after each network boundary, including interruption mid-tail.
void grouped_hit_tail(const fs::path& path) {
    MinerLedger ledger(path, "miner-test");
    const auto epoch = ledger.next_connection();
    const auto plan = ledger.claim(job(), true, true);
    const auto id = plan.series;
    const auto image_path = fs::path(path.string() + ".image");
    const auto restart = [&](unsigned uncertain) {
        fs::copy_file(path, image_path, fs::copy_options::overwrite_existing);
        MinerLedger image(image_path, "miner-test");
        require(same_plan(image.claim(job()), plan, 32), "group tail changed durable prefix");
        require(image.report_json().find("\"uncertain\":" + std::to_string(uncertain)) != std::string::npos,
                "group tail changed durable send state");
        rejects([&] { image.reserve_attempt(id, 31, true); }, "replay of interrupted group tail");
    };
    for (unsigned i = 0; i < 32; ++i) ledger.reserve_attempt(id, i, true);
    ledger.finish(id, 0, AttemptOutcome::found);
    const auto hit = checkpoint(path);
    restart(0);
    ledger.finish(id, 1, AttemptOutcome::miss);
    require(checkpoint(path) == hit, "miss rewrote the hit snapshot");
    ledger.intent(id, 0, epoch, 7);
    const auto intent = checkpoint(path);
    require(intent != hit, "intent was deferred");
    ledger.finish(id, 2, AttemptOutcome::miss);
    require(checkpoint(path) == intent, "miss rewrote the intent snapshot");
    restart(1);
    ledger.response(id, 0, epoch, 7, true);
    const auto ack = checkpoint(path);
    require(ack != intent, "ACK was deferred");
    for (unsigned i = 3; i < 31; ++i) ledger.finish(id, i, AttemptOutcome::miss);
    require(checkpoint(path) == ack, "intermediate misses rewrote the ACK snapshot");
    restart(0);
    ledger.finish(id, 31, AttemptOutcome::miss);
    require(checkpoint(path) != ack, "last miss did not settle the tail");
    restart(0);
    ledger.reserve_attempt(id, 32, true);
    fs::copy_file(path, image_path, fs::copy_options::overwrite_existing);
    MinerLedger image(image_path, "miner-test");
    require(image.claim(job()).series == id + 1, "next group lost or extended coverage");
}

void mixed_hit_tail(const fs::path& path) {
    MinerLedger ledger(path, "miner-test");
    const auto epoch = ledger.next_connection();
    const auto id = ledger.claim(job(), true, true).series;
    for (unsigned i = 0; i < 7; ++i) ledger.reserve_attempt(id, i, i != 2);
    ledger.finish(id, 0, AttemptOutcome::found);
    const auto hit = checkpoint(path);
    ledger.finish(id, 6, AttemptOutcome::miss);
    require(checkpoint(path) == hit, "out-of-order grouped miss rewrote snapshot");
    ledger.lose_connection(epoch);
    const auto flushed = checkpoint(path);
    require(flushed != hit, "clean disconnect did not flush pending misses");
    const auto next_epoch = ledger.next_connection();
    const auto connected = checkpoint(path);
    ledger.finish(id, 2, AttemptOutcome::miss);
    const auto plain = checkpoint(path);
    require(plain != connected, "ordinary miss was deferred");
    ledger.finish(id, 3, AttemptOutcome::cancelled);
    const auto cancelled = checkpoint(path);
    require(cancelled != plain, "cancellation was deferred");
    ledger.finish(id, 4, AttemptOutcome::error);
    const auto error = checkpoint(path);
    require(error != cancelled, "error was deferred");
    ledger.finish(id, 1, AttemptOutcome::found);
    require(checkpoint(path) != error, "second hit was deferred");
    ledger.intent(id, 1, next_epoch, 8);
    ledger.lose_connection(next_epoch);
    const auto disconnected = checkpoint(path);
    ledger.finish(id, 5, AttemptOutcome::miss);
    require(checkpoint(path) != disconnected, "out-of-order final miss did not settle");
    const auto image_path = fs::path(path.string() + ".image");
    fs::copy_file(path, image_path);
    MinerLedger image(image_path, "miner-test");
    require(image.claim(job()).index == 7, "lost mixed group prefix");
    require(image.report_json().find("\"uncertain\":1") != std::string::npos, "lost interrupted intent");
}

// Optional CPU-only timing. Publish a hit and its ACK before settling
// the remaining reserved misses. Exclude setup and all protocol writes.
void time_hit_tail(const fs::path& dir) {
    using Clock = std::chrono::steady_clock;
    for (const unsigned hit : {0u, 15u, 30u}) {
        std::array<double, 9> samples{};
        for (std::size_t n = 0; n < samples.size(); ++n) {
            const auto path = dir / ("timed-" + std::to_string(hit) + "-" + std::to_string(n));
            MinerLedger ledger(path, "miner-test");
            const auto epoch = ledger.next_connection();
            const auto plan = ledger.claim(job(), true, true);
            for (unsigned i = 0; i < 32; ++i) ledger.reserve_attempt(plan.series, i, true);
            for (unsigned i = 0; i < hit; ++i) ledger.finish(plan.series, i, AttemptOutcome::miss);
            ledger.finish(plan.series, hit, AttemptOutcome::found);
            ledger.intent(plan.series, hit, epoch, 1);
            ledger.response(plan.series, hit, epoch, 1, true);
            const auto start = Clock::now();
            for (unsigned i = hit + 1; i < 32; ++i) ledger.finish(plan.series, i, AttemptOutcome::miss);
            samples[n] = std::chrono::duration<double, std::milli>(Clock::now() - start).count();
            require(same_plan(ledger.claim(job()), plan, 32), "timed tail changed progress");
        }
        std::cout << "hit " << hit << " tail_ms";
        for (auto ms : samples) std::cout << " " << ms;
        std::cout << "\n";
    }
}

} // namespace

int main(int argc, char** argv) {
    try {
        TemporaryDirectory dir;
        if (argc == 2 && std::string(argv[1]) == "--time-hit-tail") {
            time_hit_tail(dir.root);
            return 0;
        }
        if (argc != 1) throw std::invalid_argument("expected no arguments or --time-hit-tail");
        continuation(dir.root / "continue.ledger");
        panel_identity(dir.root / "panel.ledger", {1024, 2048}, {1024, 4096});
        panel_identity(dir.root / "xwide.ledger", {1024, 8192}, {1024, 16384});
        panel_identity(dir.root / "compact.ledger", {1536, 5120}, {1024, 8192});
        panel_identity(dir.root / "tall.ledger", {1024, 8192}, {2048, 8192});
        panel_identity(dir.root / "xtall.ledger", {4096, 8192}, {8192, 8192});
        uncertain_is_not_resubmitted(dir.root / "uncertain.ledger");
        failures(dir.root);
        long_run_stays_bounded(dir.root / "long.ledger");
        folded_outcomes(dir.root / "folded.ledger");
        fold_boundaries(dir.root);
        grouped_hit_tail(dir.root / "group-hit.ledger");
        mixed_hit_tail(dir.root / "mixed-hit.ledger");
        grouped_writes(dir.root / "plain-writes.ledger", false);
        grouped_writes(dir.root / "group-writes.ledger", true);
        grouped_writes(dir.root / "combined-writes.ledger", true, true);
        window_rollover(dir.root / "window.ledger");
        window_extension_guards(dir.root / "extension-guards.ledger");
        window_transitions(dir.root / "window-transitions.ledger");
        window_identity(dir.root / "window-identity.ledger");
        precovered_before_launch(dir.root / "before-clean.ledger", true);
        precovered_before_launch(dir.root / "before-crash.ledger", false);
        group_restart(dir.root / "combined-clean.ledger", true, true);
        group_restart(dir.root / "combined-crash.ledger", false, true);
        group_restart(dir.root / "clean.ledger", true);
        group_restart(dir.root / "crash.ledger", false);
        group_transitions(dir.root / "group-transitions.ledger");
        churn(dir.root / "churn.ledger");
        interrupted_spill(dir.root / "interrupt.ledger");
        large_legacy_checkpoint(dir.root / "large.ledger");
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
    std::cout << "miner ledger checks: " << checks << '\n';
    return 0;
}
