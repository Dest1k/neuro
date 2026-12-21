// SPDX-License-Identifier: MIT
// Linux, single-threaded CPU test. All outcomes are synthetic.
#include "neuro/miner_ledger.hpp"
#include "neuro/pearl_input.hpp"

#include <cerrno>
#include <cstdint>
#include <cstdlib>
#include <filesystem>
#include <iostream>
#include <stdexcept>
#include <string>
#include <system_error>
#include <sys/wait.h>
#include <unistd.h>

namespace {
namespace fs = std::filesystem;
using namespace neuro::host;
constexpr char scope[] = "yield16-offline";
constexpr std::uint32_t limit = neuro::pearl::max_attempts;
static_assert(limit == 64);

void check(bool ok, const char* message) {
    if (!ok) throw std::runtime_error(message);
}

template<class F> void reject(MinerLedger& ledger, const char* reason, F action) {
    const auto before = ledger.report_json();
    try {
        action();
    } catch (const std::runtime_error& error) {
        if (error.what() != std::string("miner ledger: ") + reason) throw;
        check(ledger.healthy() && ledger.report_json() == before, "refusal changed ledger state");
        return;
    }
    throw std::runtime_error(std::string("expected refusal: ") + reason);
}

struct Scratch {
    char name[64] = "/tmp/neuro-yield16-XXXXXX";
    Scratch() { check(::mkdtemp(name) != nullptr, "mkdtemp failed"); }
    Scratch(const Scratch&) = delete;
    Scratch& operator=(const Scratch&) = delete;
    ~Scratch() {
        std::error_code ec;
        fs::remove_all(name, ec);
    }
};

Job fixture(std::uint64_t connection) {
    Job job;
    job.job_id = "offline-yield16";
    job.connection = connection;
    job.shape = {1536, 5120};
    job.cert_version = 3;
    job.target[2] = 8;
    for (std::size_t i = 0; i < job.header.size(); ++i)
        job.header[i] = static_cast<std::uint8_t>(i + 3);
    return job;
}

MinerPlan claim(MinerLedger& ledger) {
    return ledger.claim(fixture(ledger.connection()), /*precover_new=*/true,
                        /*precover_window=*/false);
}

void prefix(MinerLedger& ledger, const MinerPlan& first, std::uint32_t index) {
    const auto next = claim(ledger);
    check(next.series == first.series && next.seed == first.seed && next.index == index,
          "wrong series, seed or next index");
}

void reserve_pair(MinerLedger& ledger, const MinerPlan& first, std::uint32_t index) {
    prefix(ledger, first, index);
    ledger.reserve_attempt(first.series, index, /*reserve_group=*/true);
    ledger.reserve_attempt(first.series, index + 1, /*reserve_group=*/true);
}

void misses(MinerLedger& ledger, const MinerPlan& first, std::uint32_t count) {
    for (std::uint32_t i = 0; i < count; i += 2) {
        reserve_pair(ledger, first, i);
        ledger.finish(first.series, i, AttemptOutcome::miss);
        ledger.finish(first.series, i + 1, AttemptOutcome::miss);
    }
}

constexpr auto spent = "attempt is already consumed, skipped or exhausted";
constexpr auto sent = "send requires an unsent found attempt";
constexpr auto unmatched = "response does not match a live pending intent";

void exact_restart(const fs::path& path) {
    MinerPlan first;
    std::uint64_t epoch;
    {
        MinerLedger ledger(path, scope);
        epoch = ledger.next_connection();
        first = claim(ledger);
        check(first.index == 0, "fresh series starts past zero");
        misses(ledger, first, 16);
        reserve_pair(ledger, first, 16);
        ledger.finish(first.series, 16, AttemptOutcome::miss);
        ledger.finish(first.series, 17, AttemptOutcome::cancelled);
        prefix(ledger, first, 18);
        // No clean-disconnect write to hide a missing cancellation checkpoint.
    }
    const auto id = first.series;
    {
        MinerLedger ledger(path, scope);
        prefix(ledger, first, 18);
        for (std::uint32_t i = 0; i < 18; ++i)
            reject(ledger, spent, [&] { ledger.reserve_attempt(id, i, true); });
        reject(ledger, sent, [&] { ledger.intent(id, 17, epoch, 1); });
        reserve_pair(ledger, first, 18);
        ledger.finish(id, 18, AttemptOutcome::found);
        ledger.finish(id, 19, AttemptOutcome::miss);
        ledger.intent(id, 18, epoch, 2);
        reject(ledger, sent, [&] { ledger.intent(id, 18, epoch, 3); });
        // No response and no lose_connection. Opening must resolve the intent.
    }
    {
        MinerLedger ledger(path, scope);
        prefix(ledger, first, 20);
        check(ledger.report_json().find("\"next\":20,\"uncertain\":1}") != std::string::npos,
              "lost response was not accounted for");
        reject(ledger, unmatched, [&] { ledger.response(id, 18, epoch, 2, true); });
        reject(ledger, sent, [&] { ledger.intent(id, 18, epoch, 4); });
        reject(ledger, spent, [&] { ledger.reserve_attempt(id, 18, true); });
        const auto fresh = ledger.next_connection();
        check(fresh > epoch, "connection was reused");
        reject(ledger, sent, [&] { ledger.intent(id, 18, fresh, 5); });
        reserve_pair(ledger, first, 20);
        ledger.finish(id, 20, AttemptOutcome::found);
        ledger.finish(id, 21, AttemptOutcome::miss);
        ledger.intent(id, 20, fresh, 6);
        ledger.response(id, 20, fresh, 6, true);
        reject(ledger, unmatched, [&] { ledger.response(id, 20, fresh, 6, true); });
        reject(ledger, sent, [&] { ledger.intent(id, 20, fresh, 7); });
        ledger.lose_connection(fresh);
    }
    MinerLedger ledger(path, scope);
    prefix(ledger, first, 22);
    check(ledger.report_json().find("\"next\":22,\"uncertain\":1}") != std::string::npos,
          "unrelated acknowledgement changed the lost response");
    reject(ledger, sent, [&] { ledger.intent(id, 20, ledger.connection(), 8); });
}

void process_loss(const fs::path& root) {
    // Copy an empty closed checkpoint so the reference and both children
    // derive identical seeds. No job pages or writer locks exist in this image.
    const auto empty = root / "empty";
    {
        MinerLedger initial(empty, scope);
        initial.next_connection();
    }
    const auto control = root / "control";
    fs::copy_file(empty, control);
    MinerPlan first, successor;
    {
        MinerLedger ledger(control, scope);
        first = claim(ledger);
        misses(ledger, first, limit);
        successor = claim(ledger);
        check(successor.series == first.series + 1 && successor.seed != first.seed &&
              successor.index == 0, "invalid reference after one complete series");
    }
    for (std::uint32_t start : {0u, 16u}) {
        const auto path = root / ("crash-" + std::to_string(start));
        fs::copy_file(empty, path);
        const pid_t child = ::fork();
        check(child >= 0, "fork failed");
        if (child == 0) {
            try {
                MinerLedger ledger(path, scope);
                misses(ledger, first, start);
                reserve_pair(ledger, first, start);
                prefix(ledger, first, start + 2);
                ::_exit(42);  // No finish, disconnect, destructor or flush.
            } catch (...) {
                ::_exit(1);
            }
        }
        int status = 0;
        pid_t waited;
        do { waited = ::waitpid(child, &status, 0); } while (waited < 0 && errno == EINTR);
        check(waited == child && WIFEXITED(status) && WEXITSTATUS(status) == 42,
              "child did not reach the crash boundary");
        MinerLedger recovered(path, scope);
        prefix(recovered, successor, 0);
        reject(recovered, "unknown series", [&] { recovered.reserve_attempt(first.series, start, true); });
    }
}
}  // namespace

int main() {
    try {
        Scratch scratch;
        const fs::path root(scratch.name);
        exact_restart(root / "exact");
        process_loss(root);
        std::cout << "YIELD16 ledger OK: exact restart 18, lost response retained, "
                     "no resubmission, width 2 crash bounded to one 64-slot series\n";
        return 0;
    } catch (const std::exception& e) {
        std::cerr << "YIELD16 ledger: " << e.what() << '\n';
        return 1;
    }
}
