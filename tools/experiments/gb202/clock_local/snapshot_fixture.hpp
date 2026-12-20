// SPDX-License-Identifier: MIT
// Local POSIX fixtures for the WITNESS38 and WITNESS40 CPU experiments.
#pragma once
#include <algorithm>
#include <cerrno>
#include <chrono>
#include <csignal>
#include <cstdint>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <map>
#include <optional>
#include <poll.h>
#include <sstream>
#include <stdexcept>
#include <string>
#include <vector>
#include <sys/file.h>
#include <sys/socket.h>
#include <sys/wait.h>
#include <fcntl.h>
#include <unistd.h>

namespace {
namespace fs = std::filesystem;
enum class Type : std::uint32_t { execute = 1, allow = 2, deny = 3 };
enum class Phase : std::uint32_t { attempted = 1, done = 2, acked = 3 };
struct Message { Type type; std::uint64_t issue; std::uint64_t sender; };
struct JournalEntry { std::uint64_t issue; Phase phase; std::uint64_t writer; };
struct EffectRecord { std::uint64_t issue; std::uint64_t requester; std::uint64_t writer; };
struct Outcome { int status; std::uint64_t writer; std::optional<Message> response; };
struct UnavailableJournal {};
constexpr int external_unavailable = 91;
constexpr int external_invalid = 92;

int checks = 0;
void check(bool condition, int line = __builtin_LINE()) {
    if (!condition) throw std::runtime_error("snapshot fixture line " + std::to_string(line));
}
void echeck(bool condition) {
    ++checks;
    if (!condition) throw std::runtime_error("case " + std::to_string(checks));
}
void write_all(int fd, const char* data, std::size_t size) {
    std::size_t done = 0;
    while (done < size) {
        const auto n = ::write(fd, data + done, size - done);
        if (n < 0 && errno == EINTR) continue;
        check(n > 0);
        done += static_cast<std::size_t>(n);
    }
}
template <typename T>
void write_value(int fd, const T& value) {
    write_all(fd, reinterpret_cast<const char*>(&value), sizeof value);
}
template <typename T>
std::optional<T> read_value(int fd) {
    pollfd input{fd, POLLIN, 0};
    int ready;
    do { ready = ::poll(&input, 1, -1); } while (ready < 0 && errno == EINTR);
    check(ready > 0);
    T value;
    auto* data = reinterpret_cast<char*>(&value);
    std::size_t done = 0;
    while (done < sizeof value) {
        const auto n = ::read(fd, data + done, sizeof value - done);
        if (n < 0 && errno == EINTR) continue;
        if (n == 0) {
            check(done == 0);
            return std::nullopt;
        }
        check(n > 0);
        done += static_cast<std::size_t>(n);
    }
    return value;
}
int wait_for(pid_t pid) {
    int status = 0;
    pid_t done;
    do { done = ::waitpid(pid, &status, 0); } while (done < 0 && errno == EINTR);
    check(done == pid);
    return status;
}
struct Process {
    pid_t pid = -1;
    Process() = default;
    Process(const Process&) = delete;
    Process& operator=(const Process&) = delete;
    Process(Process&& other) noexcept : pid(other.pid) { other.pid = -1; }
    Process& operator=(Process&&) = delete;
    ~Process() {
        if (pid <= 0) return;
        ::kill(pid, SIGKILL);
        while (::waitpid(pid, nullptr, 0) < 0 && errno == EINTR) {}
    }
    int wait() {
        const int status = wait_for(pid);
        pid = -1;
        return status;
    }
};
bool exited_with(int status, int code) { return WIFEXITED(status) && WEXITSTATUS(status) == code; }

void persist(const fs::path& path, int flags, const std::string& record) {
    int fd;
    do { fd = ::open(path.c_str(), O_WRONLY | flags, 0600); } while (fd < 0 && errno == EINTR);
    check(fd >= 0);
    try {
        write_all(fd, record.data(), record.size());
        check(::fsync(fd) == 0);
    } catch (...) {
        ::close(fd);
        throw;
    }
    check(::close(fd) == 0);
}
std::string fields(std::uint64_t issue, std::uint64_t middle, std::uint64_t writer) {
    return std::to_string(issue) + " " + std::to_string(middle) + " " + std::to_string(writer);
}
void append_journal(const fs::path& root, std::uint64_t issue, Phase phase) {
    persist(root / "journal.log", O_APPEND,
            fields(issue, static_cast<std::uint32_t>(phase), ::getpid()) + "\n");
}
void write_effect(const fs::path& root, std::uint64_t issue, std::uint64_t requester) {
    const auto directory = root / "effects";
    fs::create_directories(directory);
    const auto path = directory / ("effect-" + std::to_string(issue) + "-" +
                                   std::to_string(::getpid()) + ".log");
    persist(path, O_CREAT | O_EXCL, fields(issue, requester, ::getpid()) + "\n");
}
std::vector<JournalEntry> read_journal(const fs::path& root) {
    std::vector<JournalEntry> entries;
    std::ifstream input(root / "journal.log");
    if (!input.is_open()) throw UnavailableJournal{};
    std::string line;
    check(std::getline(input, line) && !input.eof() && line == "W38");
    std::map<std::uint64_t, JournalEntry> previous;
    while (std::getline(input, line)) {
        check(!input.eof());
        std::istringstream row(line);
        std::uint64_t issue, writer;
        std::uint32_t phase;
        check(bool(row >> issue >> phase >> writer));
        check(issue > 0 && writer > 0 && phase >= 1 && phase <= 3 && line == fields(issue, phase, writer));
        const auto prior = previous.find(issue);
        if (prior == previous.end()) {
            check(phase == static_cast<std::uint32_t>(Phase::attempted));
        } else {
            check(prior->second.writer == writer);
            check(phase == static_cast<std::uint32_t>(prior->second.phase) + 1);
        }
        entries.push_back(JournalEntry{issue, static_cast<Phase>(phase), writer});
        previous[issue] = entries.back();
    }
    check(input.eof() && !input.bad());
    return entries;
}
std::optional<Phase> latest_phase(const std::vector<JournalEntry>& entries, std::uint64_t issue) {
    std::optional<Phase> result;
    for (const auto& entry : entries) if (entry.issue == issue) result = entry.phase;
    return result;
}
std::vector<EffectRecord> read_effects(const fs::path& root) {
    std::vector<EffectRecord> records;
    const auto directory = root / "effects";
    if (!fs::exists(directory)) return records;
    for (const auto& entry : fs::directory_iterator(directory)) {
        check(entry.is_regular_file());
        std::ifstream input(entry.path());
        EffectRecord record{};
        check(bool(input >> record.issue >> record.requester >> record.writer));
        check(record.issue > 0 && record.requester > 0 && record.writer > 0);
        check(entry.path().filename() == "effect-" + std::to_string(record.issue) + "-" +
                                         std::to_string(record.writer) + ".log");
        check(input.get() == '\n' && input.peek() == std::char_traits<char>::eof() && !input.bad());
        records.push_back(record);
    }
    std::sort(records.begin(), records.end(), [](const auto& left, const auto& right) {
        return left.issue < right.issue || (left.issue == right.issue && left.writer < right.writer);
    });
    return records;
}
std::string bytes(const fs::path& path) {
    std::ifstream input(path, std::ios::binary);
    check(input.is_open());
    return {std::istreambuf_iterator<char>(input), std::istreambuf_iterator<char>()};
}

struct LocalLock {
    int fd = -1;
    explicit LocalLock(const fs::path& root) {
        fd = ::open((root / "owner.lock").c_str(), O_RDWR);
        check(fd >= 0);
        check(::flock(fd, LOCK_EX) == 0);
    }
    LocalLock(const LocalLock&) = delete;
    LocalLock& operator=(const LocalLock&) = delete;
    ~LocalLock() {
        if (fd < 0) return;
        check(::flock(fd, LOCK_UN) == 0);
        check(::close(fd) == 0);
    }
};

} // namespace
