// SPDX-License-Identifier: MIT
// Show why a valid rolled-back prefix needs an independent consume history.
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
    if (!condition) throw std::runtime_error("snapshot prefix fixture line " + std::to_string(line));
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

struct Executor {
    Process process;
    int control = -1;
};
Executor spawn_owner(const fs::path& client, const fs::path& external, bool use_external,
                     std::uint64_t issue) {
    int pair[2];
    check(::socketpair(AF_UNIX, SOCK_STREAM, 0, pair) == 0);
    Executor executor;
    executor.control = pair[0];
    const pid_t pid = ::fork();
    check(pid >= 0);
    if (pid == 0) {
        ::close(pair[0]);
        try {
            const auto request = read_value<Message>(pair[1]);
            check(request && request->type == Type::execute && request->issue == issue &&
                  request->sender == static_cast<std::uint64_t>(::getppid()));
            LocalLock lock(client);
            const auto client_entries = read_journal(client);
            std::vector<JournalEntry> external_entries;
            if (use_external) {
                try {
                    external_entries = read_journal(external);
                } catch (const UnavailableJournal&) {
                    _exit(external_unavailable);
                } catch (const std::runtime_error&) {
                    _exit(external_invalid);
                }
            }
            if (latest_phase(client_entries, issue) || latest_phase(external_entries, issue)) {
                write_value(pair[1], Message{Type::deny, issue, static_cast<std::uint64_t>(::getpid())});
                _exit(0);
            }
            append_journal(client, issue, Phase::attempted);
            if (use_external) append_journal(external, issue, Phase::attempted);
            write_effect(external, issue, request->sender);
            append_journal(client, issue, Phase::done);
            if (use_external) append_journal(external, issue, Phase::done);
            write_value(pair[1], Message{Type::allow, issue, static_cast<std::uint64_t>(::getpid())});
            // This phase records a successful send, not receipt by the parent.
            append_journal(client, issue, Phase::acked);
            if (use_external) append_journal(external, issue, Phase::acked);
            _exit(0);
        } catch (...) {
            _exit(90);
        }
    }
    ::close(pair[1]);
    executor.process.pid = pid;
    write_value(executor.control, Message{Type::execute, issue, static_cast<std::uint64_t>(::getpid())});
    return executor;
}
Outcome wait_owner(Executor executor) {
    const auto pid = static_cast<std::uint64_t>(executor.process.pid);
    const auto status = executor.process.wait();
    const auto response = read_value<Message>(executor.control);
    check(!read_value<Message>(executor.control));
    ::close(executor.control);
    return {status, pid, response};
}
bool response_is(const Outcome& outcome, Type type, std::uint64_t issue) {
    return outcome.response && outcome.response->type == type && outcome.response->issue == issue &&
           outcome.response->sender == outcome.writer;
}

void initialize(const fs::path& root) {
    fs::create_directories(root / "client");
    fs::create_directories(root / "external");
    persist(root / "client" / "journal.log", O_CREAT | O_EXCL,
            "W38\n1 1 1\n1 2 1\n1 3 1\n");
    persist(root / "external" / "journal.log", O_CREAT | O_EXCL, "W38\n");
    persist(root / "client" / "owner.lock", O_CREAT | O_EXCL, "");
    fs::create_directory(root / "prefix");
    fs::copy_file(root / "client" / "journal.log", root / "prefix" / "journal.log");
    fs::copy_file(root / "client" / "owner.lock", root / "prefix" / "owner.lock");
}
void rollback(const fs::path& root) {
    fs::remove_all(root / "client");
    check(fs::create_directory(root / "client"));
    fs::copy_file(root / "prefix" / "journal.log", root / "client" / "journal.log");
    fs::copy_file(root / "prefix" / "owner.lock", root / "client" / "owner.lock");
    echeck(bytes(root / "client" / "journal.log") == "W38\n1 1 1\n1 2 1\n1 3 1\n");
}
void check_history(const fs::path& root, std::uint64_t first_issue, std::uint64_t first_pid,
                   std::uint64_t second_issue, std::uint64_t second_pid) {
    const auto entries = read_journal(root);
    echeck(entries.size() == 6);
    for (std::size_t i = 0; i < entries.size(); ++i) {
        echeck(entries[i].issue == (i < 3 ? first_issue : second_issue) &&
               entries[i].writer == (i < 3 ? first_pid : second_pid) &&
               static_cast<std::uint32_t>(entries[i].phase) == i % 3 + 1);
    }
}
void check_effects(const fs::path& root, const std::map<std::uint64_t, std::uint64_t>& by_pid) {
    const auto effects = read_effects(root / "external");
    echeck(effects.size() == by_pid.size());
    for (const auto& effect : effects) {
        const auto it = by_pid.find(effect.writer);
        echeck(it != by_pid.end() && it->second == effect.issue &&
               effect.requester == static_cast<std::uint64_t>(::getpid()));
    }
}
void negative_control(const fs::path& root) {
    initialize(root);
    const auto first = wait_owner(spawn_owner(root / "client", root / "external", false, 7));
    echeck(response_is(first, Type::allow, 7) && exited_with(first.status, 0));
    check_history(root / "client", 1, 1, 7, first.writer);
    check_effects(root, {{first.writer, 7}});
    rollback(root);
    const auto second = wait_owner(spawn_owner(root / "client", root / "external", false, 7));
    echeck(response_is(second, Type::allow, 7) && exited_with(second.status, 0));
    echeck(first.writer != second.writer);
    check_effects(root, {{first.writer, 7}, {second.writer, 7}});
    check_history(root / "client", 1, 1, 7, second.writer);
    echeck(bytes(root / "external" / "journal.log") == "W38\n");
}

void guard_control(const fs::path& root) {
    initialize(root);
    const auto first = wait_owner(spawn_owner(root / "client", root / "external", true, 7));
    echeck(response_is(first, Type::allow, 7) && exited_with(first.status, 0));
    check_history(root / "client", 1, 1, 7, first.writer);
    check_effects(root, {{first.writer, 7}});
    const auto good = bytes(root / "external" / "journal.log");
    echeck(good == "W38\n" + fields(7, 1, first.writer) + "\n" +
                   fields(7, 2, first.writer) + "\n" + fields(7, 3, first.writer) + "\n");
    fs::copy_file(root / "external" / "journal.log", root / "external-good.log");
    rollback(root);
    const auto prefix_before_failures = bytes(root / "client" / "journal.log");
    const auto deny_replay = [&]() {
        const auto second = wait_owner(spawn_owner(root / "client", root / "external", true, 7));
        echeck(response_is(second, Type::deny, 7) && exited_with(second.status, 0));
        echeck(bytes(root / "client" / "journal.log") == prefix_before_failures);
        echeck(bytes(root / "external" / "journal.log") == good);
        check_effects(root, {{first.writer, 7}});
    };
    deny_replay();
    check(fs::remove(root / "external" / "journal.log"));
    const auto missing = wait_owner(spawn_owner(root / "client", root / "external", true, 7));
    echeck(exited_with(missing.status, external_unavailable) && !missing.response);
    check_effects(root, {{first.writer, 7}});
    echeck(bytes(root / "client" / "journal.log") == prefix_before_failures &&
           !fs::exists(root / "external" / "journal.log"));

    const std::string contradictory = "W38\n7 1 43\n7 1 43\n";
    persist(root / "external" / "journal.log", O_CREAT | O_TRUNC, contradictory);
    const auto invalid = wait_owner(spawn_owner(root / "client", root / "external", true, 7));
    echeck(exited_with(invalid.status, external_invalid) && !invalid.response);
    check_effects(root, {{first.writer, 7}});
    echeck(bytes(root / "client" / "journal.log") == prefix_before_failures &&
           bytes(root / "external" / "journal.log") == contradictory);

    echeck(bytes(root / "external-good.log") == good);
    fs::copy_file(root / "external-good.log", root / "external" / "journal.log",
                  fs::copy_options::overwrite_existing);
    echeck(bytes(root / "external" / "journal.log") == good);
    deny_replay();
    const auto independent = wait_owner(spawn_owner(root / "client", root / "external", true, 8));
    echeck(response_is(independent, Type::allow, 8) && exited_with(independent.status, 0));
    echeck(first.writer != independent.writer);
    check_effects(root, {{first.writer, 7}, {independent.writer, 8}});
    check_history(root / "client", 1, 1, 8, independent.writer);
    check_history(root / "external", 7, first.writer, 8, independent.writer);
}
} // namespace

int main(int argc, char** argv) {
    if (argc != 2) return 2;
    ::signal(SIGPIPE, SIG_IGN);
    alarm(30);
    const auto root = fs::path(argv[1]) /
        ("snapshot-prefix-" + std::to_string(std::chrono::steady_clock::now().time_since_epoch().count()) +
         "-" + std::to_string(::getpid()));
    check(fs::create_directories(root));
    negative_control(root / "rollback-only");
    guard_control(root / "external-guard");
    std::cout << "PASS " << checks << " snapshot/prefix checks, valid rollback and external history, no live admission\n";
}
