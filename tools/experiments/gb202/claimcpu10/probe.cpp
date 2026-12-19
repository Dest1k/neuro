// SPDX-License-Identifier: MIT
// Linux-only measurement of the stock MinerLedger on real local storage.
#include "fixture.hpp"

#include <cerrno>
#include <cstring>
#include <set>
#include <sys/stat.h>

namespace {
using Clock = std::chrono::steady_clock;
std::size_t claim_checks = 0;

void claim_require(bool value, const std::string& message) {
    if (!value) throw std::runtime_error(message);
    ++claim_checks;
}

struct ClaimIo {
    std::uint64_t write_calls = 0;
    std::uint64_t write_bytes = 0;
    std::uint64_t write_ns = 0;
    std::uint64_t rename_calls = 0;
    std::uint64_t rename_ns = 0;
    std::uint64_t fsync_calls = 0;
    std::uint64_t fsync_file_calls = 0;
    std::uint64_t fsync_dir_calls = 0;
    std::uint64_t fsync_ns = 0;
    std::uint64_t fsync_file_ns = 0;
    std::uint64_t fsync_dir_ns = 0;
    bool unclassified = false;
};
thread_local ClaimIo* claim_io = nullptr;
bool claim_fail_next_fsync = false;
std::uint64_t claim_injected_fsyncs = 0;

std::uint64_t claim_ns(Clock::time_point begin) {
    return static_cast<std::uint64_t>(
        std::chrono::duration_cast<std::chrono::nanoseconds>(Clock::now() - begin).count());
}

struct ClaimSample {
    std::uint64_t elapsed_ns = 0;
    ClaimIo io;
};

template<class F> ClaimSample claim_timed(F&& action) {
    ClaimSample sample;
    claim_io = &sample.io;
    const auto begin = Clock::now();
    try {
        action();
    } catch (...) {
        claim_io = nullptr;
        throw;
    }
    sample.elapsed_ns = claim_ns(begin);
    claim_io = nullptr;
    claim_require(!sample.io.unclassified, "cannot classify fsync descriptor");
    claim_require(sample.io.fsync_ns == sample.io.fsync_file_ns + sample.io.fsync_dir_ns,
                  "fsync time total differs from file plus directory");
    return sample;
}

void claim_empty_directory(const fs::path& root) {
    if (!fs::exists(root)) fs::create_directories(root);
    claim_require(fs::is_directory(root) && fs::is_empty(root), "experiment directory is not empty");
}

Job claim_job() {
    auto job = parse_message(notify("claimcpu10", easy_target())).job;
    job.shape = {128, 128};
    job.connection = 1;
    return job;
}

void claim_csv(std::ostream& out, const std::string& run, const std::string& mode,
               std::uint32_t ordinal, std::uint64_t series, std::uint32_t index,
               const char* phase, const ClaimSample& sample) {
    out << run << ',' << mode << ',' << ordinal << ',' << series << ',' << index << ',' << phase << ','
        << sample.elapsed_ns << ',' << sample.io.write_calls << ',' << sample.io.write_bytes << ','
        << sample.io.write_ns << ',' << sample.io.rename_calls << ',' << sample.io.rename_ns << ','
        << sample.io.fsync_calls << ',' << sample.io.fsync_file_calls << ',' << sample.io.fsync_dir_calls << ','
        << sample.io.fsync_ns << ',' << sample.io.fsync_file_ns << ',' << sample.io.fsync_dir_ns << '\n';
}

void claim_measure(const fs::path& root, bool grouped) {
    claim_empty_directory(root);
    const auto path = root / "ledger.bin";
    const std::string scope = "claimcpu10-measure";
    const std::string mode = grouped ? "grouped" : "ordinary";
    const std::string run = root.filename().string();
    auto job = claim_job();
    std::ofstream csv(root / "samples.csv");
    claim_require(static_cast<bool>(csv), "cannot create samples CSV");
    csv << "run,mode,series_ordinal,series_id,attempt_index,phase,elapsed_ns,write_calls,write_bytes,"
           "write_ns,rename_calls,rename_ns,fsync_calls,fsync_file_calls,fsync_dir_calls,fsync_ns,"
           "fsync_file_ns,fsync_dir_ns\n";
    std::set<std::uint64_t> ids;
    std::set<Seed> seeds;
    {
        MinerLedger ledger(path, scope);
        const auto epoch = ledger.next_connection();
        job.connection = epoch;
        for (std::uint32_t ordinal = 0; ordinal < 8; ++ordinal) {
            MinerPlan current{};
            for (std::uint32_t index = 0; index < 64; ++index) {
                MinerPlan plan{};
                const auto claim = claim_timed([&] { plan = ledger.claim(job, grouped, false); });
                claim_require(plan.index == index, "claim returned the wrong index");
                if (index == 0) {
                    current = plan;
                    claim_require(ids.insert(plan.series).second && seeds.insert(plan.seed).second,
                            "claim repeated a series or seed");
                } else {
                    claim_require(plan.series == current.series && plan.seed == current.seed,
                            "claim changed a live series");
                }
                claim_csv(csv, run, mode, ordinal, plan.series, index, "claim", claim);
                const auto reserve = claim_timed([&] { ledger.reserve_attempt(plan.series, index, grouped); });
                claim_csv(csv, run, mode, ordinal, plan.series, index, "reserve", reserve);
                const auto finish = claim_timed(
                    [&] { ledger.finish(plan.series, index, AttemptOutcome::miss); });
                claim_csv(csv, run, mode, ordinal, plan.series, index, "finish", finish);
            }
        }
        claim_require(ledger.healthy(), "measured ledger is unhealthy");
        ledger.lose_connection(epoch);
    }
    MinerLedger again(path, scope);
    const auto next = again.claim(job, grouped, false);
    claim_require(next.index == 0 && ids.insert(next.series).second && seeds.insert(next.seed).second,
            "reopen repeated work after eight series");
    claim_require(again.healthy() && again.report_json().find("\"uncertain\":0") != std::string::npos,
            "reopen is unhealthy or uncertain");
}

struct ClaimRecovery {
    bool crash_new_series = false;
    std::uint32_t crash_index = 0;
    std::uint32_t clean_index = 0;
    std::uint32_t skipped_unstarted = 0;
    std::uint32_t skipped_before_first = 0;
};

ClaimRecovery claim_recovery(const fs::path& root, bool grouped) {
    constexpr std::uint32_t completed = 7;
    constexpr std::uint32_t width = neuro::pearl::max_attempts;
    static_assert(width == 64);
    const auto path = root / (grouped ? "grouped.bin" : "ordinary.bin");
    const std::string scope = grouped ? "claimcpu10-grouped-recovery" : "claimcpu10-ordinary-recovery";
    auto job = claim_job();
    MinerPlan original{}, expected{};
    ClaimRecovery result;
    {
        MinerLedger ledger(path, scope);
        const auto epoch = ledger.next_connection();
        job.connection = epoch;
        // An ordinary single-series run from the same durable root supplies
        // the successor ID and seed independently of the grouped checkpoint.
        const auto reference = path.string() + ".reference";
        claim_require(fs::copy_file(path, reference), "cannot copy reference prefix");
        MinerLedger control(reference, scope);
        const auto first = control.claim(job, false, false);
        original = ledger.claim(job, grouped, false);
        claim_require(original.series == first.series && original.seed == first.seed &&
                      original.index == 0 && first.index == 0, "initial plan mismatch");
        if (grouped) {
            for (std::uint32_t i = 0; i < width; ++i) {
                control.reserve_attempt(first.series, i, false);
                control.finish(first.series, i, AttemptOutcome::miss);
            }
            expected = control.claim(job, false, false);
            claim_require(expected.series == first.series + 1 && expected.index == 0 &&
                          expected.seed != first.seed, "invalid reference successor");
        }
        auto snapshot = [&](std::uint32_t done) {
            const auto crash = path.string() + ".crash-" + std::to_string(done);
            claim_require(fs::copy_file(path, crash), "cannot copy the durable crash image");
            MinerLedger image(crash, scope);
            const auto next = image.claim(job, grouped, false);
            const auto& id = grouped ? expected : first;
            claim_require(next.series == id.series && next.seed == id.seed &&
                          next.index == (grouped ? 0u : done), "recovery skipped or repeated work");
            const auto advanced = (next.series - original.series) * width + next.index;
            claim_require(advanced >= done && advanced - done <= width, "invalid crash prefix");
            claim_require(image.healthy() && image.report_json().find("\"uncertain\":0") != std::string::npos,
                          "crash recovery is unhealthy or uncertain");
            if (done == completed) {
                result.crash_new_series = next.series != original.series;
                result.crash_index = next.index;
            }
            return static_cast<std::uint32_t>(advanced - done);
        };
        result.skipped_before_first = snapshot(0);
        for (std::uint32_t index = 0; index < completed; ++index) {
            ledger.reserve_attempt(original.series, index, grouped);
            ledger.finish(original.series, index, AttemptOutcome::miss);
        }
        result.skipped_unstarted = snapshot(completed);
        ledger.lose_connection(epoch);
    }
    MinerLedger resumed(path, scope);
    const auto next = resumed.claim(job, grouped, false);
    result.clean_index = next.index;
    claim_require(next.series == original.series && next.seed == original.seed && next.index == completed,
            "clean shutdown skipped or repeated work");
    bool duplicate_rejected = false;
    try {
        resumed.reserve_attempt(original.series, completed - 1, grouped);
    } catch (const std::exception&) {
        duplicate_rejected = true;
    }
    claim_require(duplicate_rejected && resumed.healthy(),
            "a completed attempt was accepted again after clean reopen");
    claim_require(resumed.report_json().find("\"uncertain\":0") != std::string::npos,
            "clean reopen is uncertain");
    return result;
}

void claim_storage_error(const fs::path& root, bool fail_claim) {
    const auto path = root / (fail_claim ? "claim-error.bin" : "reserve-error.bin");
    const std::string scope = "claimcpu10-storage-error";
    auto job = claim_job();
    MinerPlan expected{};
    {
        MinerLedger ledger(path, scope);
        job.connection = ledger.next_connection();
        if (!fail_claim) (void)ledger.claim(job, false, false);
        const auto reference = path.string() + ".reference";
        claim_require(fs::copy_file(path, reference), "cannot copy pre-error state");
        MinerLedger control(reference, scope);
        expected = control.claim(job, false, false);
        const auto before = claim_injected_fsyncs;
        claim_fail_next_fsync = true;
        const auto attempt = claim_timed([&] {
            try {
                if (fail_claim) (void)ledger.claim(job, true, false);
                else ledger.reserve_attempt(expected.series, 0, true);
            } catch (const std::runtime_error& error) {
                if (std::string(error.what()) == "miner ledger: flush failed") return;
                throw;
            }
            throw std::runtime_error("injected file fsync failure was ignored");
        });
        claim_require(!claim_fail_next_fsync && claim_injected_fsyncs == before + 1 &&
                      attempt.io.fsync_calls == 1 && attempt.io.fsync_file_calls == 1 &&
                      attempt.io.rename_calls == 0, "incorrect failed publication");
        claim_require(!ledger.healthy(), "storage failure did not poison the writer");
        const auto retry = claim_timed([&] {
            try {
                if (fail_claim) (void)ledger.claim(job, true, false);
                else ledger.reserve_attempt(expected.series, 0, true);
            } catch (const std::runtime_error& error) {
                if (std::string(error.what()) == "miner ledger: ledger is poisoned") return;
                throw;
            }
            throw std::runtime_error("poisoned writer allowed a retry");
        });
        claim_require(!retry.io.write_calls && !retry.io.fsync_calls && !retry.io.rename_calls,
                      "poisoned ledger attempted another publication");
    }
    MinerLedger reopened(path, scope);
    const auto next = reopened.claim(job, true, false);
    claim_require(next.series == expected.series && next.seed == expected.seed &&
                  next.index == 0 && expected.index == 0 && reopened.healthy(),
                  "failed publication escaped the last committed checkpoint");
}

void claim_verify(const fs::path& root) {
    claim_empty_directory(root);
    const auto ordinary = claim_recovery(root, false);
    const auto grouped = claim_recovery(root, true);
    claim_storage_error(root, true);
    claim_storage_error(root, false);
    std::ofstream out(root / "verification.json");
    claim_require(static_cast<bool>(out), "cannot create verification JSON");
    out << "{\"schema\":\"neuro.claimcpu10.verification.v2\",\"passed\":true,\"checks\":" << claim_checks
        << ",\"ordinary\":{\"crash_new_series\":" << (ordinary.crash_new_series ? "true" : "false")
        << ",\"crash_index\":" << ordinary.crash_index << ",\"clean_index\":" << ordinary.clean_index
        << ",\"skipped_before_first\":" << ordinary.skipped_before_first
        << ",\"skipped_unstarted\":" << ordinary.skipped_unstarted << '}'
        << ",\"grouped\":{\"crash_new_series\":" << (grouped.crash_new_series ? "true" : "false")
        << ",\"crash_index\":" << grouped.crash_index << ",\"clean_index\":" << grouped.clean_index
        << ",\"skipped_before_first\":" << grouped.skipped_before_first
        << ",\"skipped_unstarted\":" << grouped.skipped_unstarted << '}'
        << ",\"storage_error\":{\"injected_fsyncs\":" << claim_injected_fsyncs
        << ",\"writer_poisoned\":true,\"committed_prefix_preserved\":true}}\n";
}
} // namespace

extern "C" ssize_t __real_write(int, const void*, std::size_t);
extern "C" int __real_rename(const char*, const char*);
extern "C" int __real_fsync(int);

extern "C" ssize_t __wrap_write(int fd, const void* data, std::size_t size) {
    const auto begin = Clock::now();
    const auto result = __real_write(fd, data, size);
    const auto elapsed = claim_ns(begin);
    if (claim_io) {
        ++claim_io->write_calls;
        if (result > 0) claim_io->write_bytes += static_cast<std::uint64_t>(result);
        claim_io->write_ns += elapsed;
    }
    return result;
}

extern "C" int __wrap_rename(const char* from, const char* to) {
    const auto begin = Clock::now();
    const auto result = __real_rename(from, to);
    const auto elapsed = claim_ns(begin);
    if (claim_io) {
        ++claim_io->rename_calls;
        claim_io->rename_ns += elapsed;
    }
    return result;
}

extern "C" int __wrap_fsync(int fd) {
    const auto begin = Clock::now();
    const bool inject = claim_fail_next_fsync;
    if (inject) {
        claim_fail_next_fsync = false;
        ++claim_injected_fsyncs;
        errno = EIO;
    }
    const int result = inject ? -1 : __real_fsync(fd);
    const int saved_errno = errno;
    const auto elapsed = claim_ns(begin);
    if (claim_io) {
        struct stat info {};
        // Report classification errors in claim_timed, outside the C wrapper.
        const bool known = ::fstat(fd, &info) == 0;
        ++claim_io->fsync_calls;
        claim_io->fsync_ns += elapsed;
        if (known && S_ISDIR(info.st_mode)) {
            ++claim_io->fsync_dir_calls;
            claim_io->fsync_dir_ns += elapsed;
        } else if (known && S_ISREG(info.st_mode)) {
            ++claim_io->fsync_file_calls;
            claim_io->fsync_file_ns += elapsed;
        } else {
            claim_io->unclassified = true;
        }
    }
    errno = saved_errno;
    return result;
}

int main(int argc, char** argv) {
    try {
        claim_require(argc >= 3 && argc <= 4,
                      "usage: claimcpu10_probe measure ordinary|grouped DIR | verify DIR");
        const std::string command = argv[1];
        if (command == "measure" && argc == 4) {
            const std::string mode = argv[2];
            claim_require(mode == "ordinary" || mode == "grouped", "unknown measurement mode");
            claim_measure(argv[3], mode == "grouped");
        } else if (command == "verify" && argc == 3) {
            claim_verify(argv[2]);
        } else {
            claim_require(false, "invalid command or argument count");
        }
        std::cout << "PASS " << command << " checks " << claim_checks << '\n';
        return 0;
    } catch (const std::exception& error) {
        std::cerr << "FAIL " << error.what() << '\n';
        return 1;
    }
}
