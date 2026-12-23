// SPDX-License-Identifier: MIT
#include "neuro/miner_ledger.hpp"

#include <cerrno>
#include <chrono>
#include <filesystem>
#include <iostream>
#include <stdexcept>
#include <string>

namespace {
namespace fs = std::filesystem;
using namespace neuro::host;

int replacements = 0;
int failure = 0;

void require(bool condition, const char* message) {
    if (!condition) throw std::runtime_error(message);
}

template<class F> void rejects(F&& action, const char* message) {
    try { action(); }
    catch (const std::exception&) { return; }
    throw std::runtime_error(message);
}

struct TempDir {
    fs::path path;
    TempDir() {
        const auto stamp = std::chrono::high_resolution_clock::now().time_since_epoch().count();
        path = fs::temp_directory_path() / ("cancel140-" + std::to_string(stamp));
        require(fs::create_directory(path), "cannot create test directory");
    }
    ~TempDir() { std::error_code error; fs::remove_all(path, error); }
};

Job job() {
    Job value;
    value.job_id = "cancel140";
    value.connection = 7;
    value.gzip = true;
    value.cert_version = 3;
    value.shape = {128, 128};
    value.target[2] = 8;
    for (std::size_t i = 0; i < value.header.size(); ++i)
        value.header[i] = static_cast<std::uint8_t>(i + 3);
    return value;
}

void reserve_group(MinerLedger& ledger, const MinerPlan& plan, std::uint32_t count = 16) {
    for (std::uint32_t i = 0; i < count; ++i) ledger.reserve_attempt(plan.series, i, true);
}

void cancel_tail(MinerLedger& ledger, const MinerPlan& plan, std::uint32_t last = 15) {
    ledger.finish(plan.series, 0, AttemptOutcome::found);
    for (std::uint32_t i = 1; i < last; ++i) ledger.finish(plan.series, i, AttemptOutcome::cancelled);
}

void complete_recovered_tail(MinerLedger& ledger, const MinerPlan& plan,
                             std::uint64_t cancelled, std::uint64_t interrupted) {
    require(plan.index == 16, "cancelled tail reused a reserved attempt");
    require(ledger.folded().cancelled == 0, "failed write credited cancelled work");
    for (std::uint32_t i = 16; i < 64; ++i) {
        ledger.reserve_attempt(plan.series, i, true);
        ledger.finish(plan.series, i, AttemptOutcome::cancelled);
    }
    const auto totals = ledger.folded();
    require(totals.misses == 0 && totals.accepted == 0 && totals.cancelled == cancelled
            && totals.rejected == 0 && totals.discarded == 1 && totals.interrupted == interrupted
            && totals.errors == 0, "recovered tail totals changed");
}

} // namespace

extern "C" {
int __real_rename(const char* source, const char* target);
int __real_fsync(int fd);

int __wrap_rename(const char* source, const char* target) {
    if (failure == 1) {
        failure = 0;
        errno = EIO;
        return -1;
    }
    if (failure == 2) failure = 3;
    ++replacements;
    return __real_rename(source, target);
}

int __wrap_fsync(int fd) {
    if (failure == 3) {
        failure = 0;
        errno = EIO;
        return -1;
    }
    return __real_fsync(fd);
}
}

int main() {
    {
        TempDir dir;
        const auto path = dir.path / "tail.ledger";
        MinerLedger ledger(path, "cancel140-test");
        const auto epoch = ledger.next_connection();
        const auto plan = ledger.claim(job());
        reserve_group(ledger, plan);
        const auto initial = replacements;
        ledger.finish(plan.series, 0, AttemptOutcome::found);
        require(replacements == initial + 1, "found did not persist immediately");
        for (std::uint32_t i = 1; i < 15; ++i) {
            ledger.finish(plan.series, i, AttemptOutcome::cancelled);
            require(replacements == initial + 1, "unfinished cancellation caused a rewrite");
        }
        ledger.finish(plan.series, 15, AttemptOutcome::cancelled);
        require(replacements == initial + 2, "cancelled tail was not one checkpoint");
        rejects([&] { ledger.finish(plan.series, 15, AttemptOutcome::cancelled); },
                "duplicate cancellation accepted");
        require(replacements == initial + 2, "duplicate caused a rewrite");

        ledger.reserve_attempt(plan.series, 16, true);
        const auto next_found = replacements;
        ledger.finish(plan.series, 16, AttemptOutcome::found);
        require(replacements == next_found + 1, "next found was not durable");
        ledger.intent(plan.series, 16, epoch, 11);
        require(replacements == next_found + 2, "send intent was not durable");
        ledger.response(plan.series, 16, epoch, 11, true);
        require(replacements == next_found + 3, "ACK was not durable");
        ledger.finish(plan.series, 0, AttemptOutcome::discarded);
        require(replacements == next_found + 4, "discard was not durable");
        for (std::uint32_t i = 17; i < 64; ++i) ledger.reserve_attempt(plan.series, i, true);
        const auto before_cancel = replacements;
        for (std::uint32_t i = 17; i < 64; ++i) {
            ledger.finish(plan.series, i, AttemptOutcome::cancelled);
            if (i == 63)
                require(replacements == before_cancel + 1, "settled cancellation did not publish the fold");
            else
                require(replacements == before_cancel, "remaining cancelled work caused a rewrite");
        }
        const auto tail_checkpoint = replacements;
        const auto next = ledger.claim(job());
        require(next.series != plan.series && next.index == 0
                && replacements == tail_checkpoint + 1, "series rollover was not one checkpoint");
        const auto totals = ledger.folded();
        require(totals.cancelled == 62 && totals.accepted == 1
                && totals.discarded == 1, "tail or ACK totals changed");
    }
    {
        TempDir dir;
        const auto path = dir.path / "single.ledger";
        MinerLedger ledger(path, "cancel140-test");
        const auto plan = ledger.claim(job());
        ledger.reserve_attempt(plan.series, 0);
        const auto initial = replacements;
        ledger.finish(plan.series, 0, AttemptOutcome::cancelled);
        require(replacements == initial + 1, "single cancellation was deferred");
    }
    {
        TempDir dir;
        const auto path = dir.path / "before.ledger";
        {
            MinerLedger ledger(path, "cancel140-test");
            const auto plan = ledger.claim(job());
            reserve_group(ledger, plan);
            cancel_tail(ledger, plan);
        }
        MinerLedger recovered(path, "cancel140-test");
        complete_recovered_tail(recovered, recovered.claim(job()), 48, 15);
    }
    {
        TempDir dir;
        const auto path = dir.path / "clean-disconnect.ledger";
        {
            MinerLedger ledger(path, "cancel140-test");
            const auto epoch = ledger.next_connection();
            const auto plan = ledger.claim(job());
            reserve_group(ledger, plan);
            cancel_tail(ledger, plan);
            const auto pending = replacements;
            ledger.lose_connection(epoch);
            require(replacements == pending + 1, "clean disconnect did not flush cancellations");
        }
        MinerLedger recovered(path, "cancel140-test");
        complete_recovered_tail(recovered, recovered.claim(job()), 62, 1);
    }
    {
        TempDir dir;
        const auto path = dir.path / "before-rename.ledger";
        {
            MinerLedger ledger(path, "cancel140-test");
            const auto plan = ledger.claim(job());
            reserve_group(ledger, plan);
            cancel_tail(ledger, plan);
            failure = 1;
            rejects([&] { ledger.finish(plan.series, 15, AttemptOutcome::cancelled); },
                    "failed rename accepted");
            require(!ledger.healthy(), "failed rename did not poison writer");
        }
        MinerLedger recovered(path, "cancel140-test");
        complete_recovered_tail(recovered, recovered.claim(job()), 48, 15);
    }
    {
        TempDir dir;
        const auto path = dir.path / "after-rename.ledger";
        {
            MinerLedger ledger(path, "cancel140-test");
            const auto plan = ledger.claim(job());
            reserve_group(ledger, plan);
            cancel_tail(ledger, plan);
            failure = 2;
            rejects([&] { ledger.finish(plan.series, 15, AttemptOutcome::cancelled); },
                    "failed parent fsync accepted");
            require(!ledger.healthy(), "failed parent fsync did not poison writer");
        }
        MinerLedger recovered(path, "cancel140-test");
        complete_recovered_tail(recovered, recovered.claim(job()), 63, 0);
    }
    std::cout << "PASS cancelled-tail durability and failure recovery\n";
}
