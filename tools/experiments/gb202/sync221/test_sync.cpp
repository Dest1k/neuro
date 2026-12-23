// SPDX-License-Identifier: MIT
// Link with: -Wl,--wrap=fsync
#include "neuro/miner_ledger.hpp"

#include <cerrno>
#include <chrono>
#include <cstddef>
#include <cstdint>
#include <filesystem>
#include <iostream>
#include <stdexcept>
#include <string>
#include <sys/stat.h>
#include <unistd.h>
#include <utility>

namespace {
namespace fs = std::filesystem;
using namespace neuro::host;
using Clock = std::chrono::steady_clock;

void require(bool value, const std::string& message) {
    if (!value) throw std::runtime_error(message);
}

struct TemporaryDirectory {
    fs::path root;
    TemporaryDirectory() {
        const auto now = std::chrono::high_resolution_clock::now().time_since_epoch().count();
        for (unsigned i = 0; i < 100; ++i) {
            auto path = fs::temp_directory_path() /
                        ("neuro-miner-ledger-" + std::to_string(now) + "-" + std::to_string(i));
            if (fs::create_directory(path)) {
                root = std::move(path);
                return;
            }
        }
        throw std::runtime_error("cannot allocate temporary test directory");
    }
    ~TemporaryDirectory() {
        std::error_code error;
        fs::remove_all(root, error);
    }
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

bool measuring = false;
bool regular_fdatasync = false;
std::uint64_t file_calls = 0;
std::uint64_t file_ns = 0;
std::uint64_t directory_calls = 0;
std::uint64_t directory_ns = 0;

std::uint64_t elapsed_ns(Clock::time_point begin, Clock::time_point finish) {
    return static_cast<std::uint64_t>(
        std::chrono::duration_cast<std::chrono::nanoseconds>(finish - begin).count());
}

}  // namespace

extern "C" {

int __real_fsync(int fd);
int __wrap_fsync(int fd) {
    struct stat info{};
    if (::fstat(fd, &info) != 0) return -1;

    const bool is_directory = S_ISDIR(info.st_mode);
    const bool is_regular = S_ISREG(info.st_mode);
    if (!is_directory && !is_regular) {
        errno = EINVAL;
        return -1;
    }
    const bool use_fdatasync = is_regular && regular_fdatasync;

    if (!measuring) {
        if (use_fdatasync) return ::fdatasync(fd);
        return __real_fsync(fd);
    }

    const auto begin = Clock::now();
    const int result = use_fdatasync ? ::fdatasync(fd) : __real_fsync(fd);
    const int saved_errno = result == 0 ? 0 : errno;
    const auto ns = elapsed_ns(begin, Clock::now());

    if (is_directory) {
        ++directory_calls;
        directory_ns += ns;
    } else {
        ++file_calls;
        file_ns += ns;
    }
    if (result != 0) errno = saved_errno;
    return result;
}

}  // extern "C"

namespace {

struct RunResult {
    std::uint64_t total_ns = 0;
    std::uint64_t file_calls = 0;
    std::uint64_t file_ns = 0;
    std::uint64_t directory_calls = 0;
    std::uint64_t directory_ns = 0;
};

RunResult run_mode(bool use_fdatasync_for_regular) {
    TemporaryDirectory directory;
    const fs::path journal = directory.root / "ledger";

    regular_fdatasync = use_fdatasync_for_regular;
    measuring = false;
    MinerLedger ledger(journal, "sync221");

    const auto one_series = [&] {
        const MinerPlan plan = ledger.claim(job(), true, false);
        require(plan.index == 0, "a fresh series must start at index zero");
        for (std::uint32_t i = 0; i < 64; ++i)
            ledger.reserve_attempt(plan.series, i, true);
        for (std::uint32_t i = 0; i < 64; ++i)
            ledger.finish(plan.series, i, AttemptOutcome::miss);
    };

    one_series();  // Warmup is outside the measured interval and counters.

    file_calls = 0;
    file_ns = 0;
    directory_calls = 0;
    directory_ns = 0;

    measuring = true;
    const auto begin = Clock::now();
    for (unsigned i = 0; i < 32; ++i) one_series();
    const auto finish = Clock::now();
    measuring = false;

    RunResult result;
    result.total_ns = elapsed_ns(begin, finish);
    result.file_calls = file_calls;
    result.file_ns = file_ns;
    result.directory_calls = directory_calls;
    result.directory_ns = directory_ns;
    require(file_calls == 32 && directory_calls == 32, "unexpected checkpoint count");
    return result;
}

void print_row(int pair, char mode, const RunResult& result) {
    std::cout << pair << ',' << mode << ',' << result.total_ns << ','
              << result.file_calls << ',' << result.file_ns << ','
              << result.directory_calls << ',' << result.directory_ns << '\n';
}

}  // namespace

int main() {
    try {
        // A: fsync for regular files and directories.
        // B: fdatasync for regular files; directories always keep __real_fsync.
        for (int pair = 0; pair < 8; ++pair) {
            if ((pair & 1) == 0) {
                print_row(pair, 'A', run_mode(false));
                print_row(pair, 'B', run_mode(true));
            } else {
                print_row(pair, 'B', run_mode(true));
                print_row(pair, 'A', run_mode(false));
            }
        }
        return 0;
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
