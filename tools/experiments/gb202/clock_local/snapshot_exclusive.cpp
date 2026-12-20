// SPDX-License-Identifier: MIT
// Demonstrate and prevent two-process consumption of one synthetic permit.
#include <algorithm>
#include <cerrno>
#include <chrono>
#include <csignal>
#include <cstdint>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <iterator>
#include <map>
#include <optional>
#include <poll.h>
#include <set>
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
enum class StageType : std::uint32_t { ready, waiting, checked, attempted, done, denied };
enum class Phase : std::uint32_t { attempted = 1, done = 2, acked = 3 };
struct Message { Type type; std::uint64_t issue; std::uint64_t sender; };
struct Stage { StageType type; std::uint64_t issue; std::uint64_t writer; };
struct JournalEntry { std::uint64_t issue; Phase phase; std::uint64_t writer; };
struct EffectRecord { std::uint64_t issue; std::uint64_t requester; std::uint64_t writer; };
struct JournalRejected {};
struct PipeClosed {};
constexpr int journal_error = 91;
constexpr int broken_pipe = 92;

int checks = 0;
void check(bool condition, int line = __builtin_LINE()) {
    if (!condition) throw std::runtime_error("snapshot exclusive fixture line " + std::to_string(line));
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
        if (n < 0 && errno == EPIPE) throw PipeClosed{};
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
    do { ready = ::poll(&input, 1, 5000); } while (ready < 0 && errno == EINTR);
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
bool killed_with(int status, int signal) { return WIFSIGNALED(status) && WTERMSIG(status) == signal; }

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
void initialize(const fs::path& root) {
    check(fs::create_directory(root));
    persist(root / "journal.log", O_CREAT | O_EXCL, "W37\n");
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
std::vector<JournalEntry> read_journal(const fs::path& root, bool allow_duplicates = false) {
    std::vector<JournalEntry> entries;
    std::ifstream input(root / "journal.log");
    std::string line;
    check(std::getline(input, line) && !input.eof() && line == "W37");
    std::map<std::uint64_t, JournalEntry> previous;
    while (std::getline(input, line)) {
        check(!input.eof());
        std::istringstream row(line);
        std::uint64_t issue, writer;
        std::uint32_t phase;
        check(bool(row >> issue >> phase >> writer));
        check(issue > 0 && writer > 0 && phase >= 1 && phase <= 3 && line == fields(issue, phase, writer));
        if (!allow_duplicates) {
            const auto prior = previous.find(issue);
            if (prior == previous.end()) {
                check(phase == static_cast<std::uint32_t>(Phase::attempted));
            } else {
                check(prior->second.writer == writer && phase <= static_cast<std::uint32_t>(Phase::acked));
                check(phase == static_cast<std::uint32_t>(prior->second.phase) + 1);
            }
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

struct LocalLock {
    int fd = -1;
    LocalLock(const fs::path& root, bool enabled, int control, std::uint64_t issue) {
        if (!enabled) return;
        fd = ::open((root / "owner.lock").c_str(), O_RDWR | O_CREAT | O_CLOEXEC, 0600);
        check(fd >= 0);
        if (::flock(fd, LOCK_EX | LOCK_NB) == 0) return;
        check(errno == EWOULDBLOCK);
        write_value(control, Stage{StageType::waiting, issue, static_cast<std::uint64_t>(::getpid())});
        int rc;
        do { rc = ::flock(fd, LOCK_EX); } while (rc < 0 && errno == EINTR);
        check(rc == 0);
    }
    LocalLock(const LocalLock&) = delete;
    LocalLock& operator=(const LocalLock&) = delete;
    ~LocalLock() { if (fd >= 0) ::close(fd); }
};

void executor_main(const fs::path& root, int control, int result, bool locked) {
    const auto request = read_value<Message>(control);
    check(request && request->type == Type::execute && request->issue > 0 && request->sender > 0);
    write_value(control, Stage{StageType::ready, request->issue, static_cast<std::uint64_t>(::getpid())});
    const auto start = read_value<Message>(control);
    check(start && start->type == Type::execute && start->issue == request->issue);

    LocalLock lock(root, locked, control, request->issue);
    std::vector<JournalEntry> entries;
    try {
        entries = read_journal(root);
    } catch (const std::runtime_error&) {
        throw JournalRejected{};
    }
    write_value(control, Stage{StageType::checked, request->issue, static_cast<std::uint64_t>(::getpid())});
    const auto proceed = read_value<Message>(control);
    check(proceed && proceed->type == Type::execute && proceed->issue == request->issue);
    if (latest_phase(entries, request->issue)) {
        write_value(control, Stage{StageType::denied, request->issue, static_cast<std::uint64_t>(::getpid())});
        write_value(result, Message{Type::deny, request->issue, static_cast<std::uint64_t>(::getpid())});
        return;
    }
    append_journal(root, request->issue, Phase::attempted);
    write_value(control, Stage{StageType::attempted, request->issue, static_cast<std::uint64_t>(::getpid())});
    const auto resume = read_value<Message>(control);
    check(resume && resume->type == Type::execute && resume->issue == request->issue);

    write_effect(root, request->issue, request->sender);
    append_journal(root, request->issue, Phase::done);
    write_value(control, Stage{StageType::done, request->issue, static_cast<std::uint64_t>(::getpid())});
    const auto finish = read_value<Message>(control);
    check(finish && finish->type == Type::execute && finish->issue == request->issue);
    write_value(result, Message{Type::allow, request->issue, static_cast<std::uint64_t>(::getpid())});
    append_journal(root, request->issue, Phase::acked);
}

struct Executor {
    Process process;
    int control = -1;
    int result = -1;
};
Executor spawn_executor(const fs::path& root, bool locked, std::uint64_t issue) {
    int control_pair[2], result_pair[2];
    check(::socketpair(AF_UNIX, SOCK_STREAM, 0, control_pair) == 0);
    check(::socketpair(AF_UNIX, SOCK_STREAM, 0, result_pair) == 0);
    Executor executor;
    executor.control = control_pair[0];
    executor.result = result_pair[0];
    const pid_t pid = ::fork();
    check(pid >= 0);
    if (pid == 0) {
        ::close(control_pair[0]);
        ::close(result_pair[0]);
        try {
            executor_main(root, control_pair[1], result_pair[1], locked);
            _exit(0);
        } catch (const JournalRejected&) {
            _exit(journal_error);
        } catch (const PipeClosed&) {
            _exit(broken_pipe);
        } catch (...) {
            _exit(90);
        }
    }
    ::close(control_pair[1]);
    ::close(result_pair[1]);
    executor.process.pid = pid;
    write_value(executor.control, Message{Type::execute, issue, static_cast<std::uint64_t>(::getpid())});
    return executor;
}
void send_stage(int fd, std::uint64_t issue) {
    write_value(fd, Message{Type::execute, issue, static_cast<std::uint64_t>(::getpid())});
}
StageType read_stage(Executor& executor, std::uint64_t issue) {
    const auto stage = read_value<Stage>(executor.control);
    echeck(stage && stage->issue == issue &&
           stage->writer == static_cast<std::uint64_t>(executor.process.pid));
    return stage->type;
}

void expect_stage(Executor& executor, std::uint64_t issue, StageType expected) {
    echeck(read_stage(executor, issue) == expected);
}

void advance(Executor& executor, std::uint64_t issue, StageType expected) {
    send_stage(executor.control, issue);
    expect_stage(executor, issue, expected);
}

void close_executor(Executor& executor) {
    check(::close(executor.control) == 0);
    if (executor.result >= 0) check(::close(executor.result) == 0);
}

void completed(Executor& executor, std::uint64_t issue, Type expected) {
    const auto pid = static_cast<std::uint64_t>(executor.process.pid);
    const auto response = read_value<Message>(executor.result);
    echeck(response && response->type == expected && response->issue == issue && response->sender == pid);
    echeck(exited_with(executor.process.wait(), 0));
    echeck(!read_value<Message>(executor.result) && !read_value<Stage>(executor.control));
    close_executor(executor);
}

bool nonblock_lock(const fs::path& root) {
    const int fd = ::open((root / "owner.lock").c_str(), O_RDWR | O_CLOEXEC);
    check(fd >= 0);
    const int rc = ::flock(fd, LOCK_EX | LOCK_NB);
    if (rc != 0) check(errno == EWOULDBLOCK);
    check(::close(fd) == 0);
    return rc == 0;
}

void verify_effects(const fs::path& root, std::uint64_t issue, std::set<std::uint64_t> writers) {
    const auto effects = read_effects(root);
    echeck(effects.size() == writers.size());
    for (const auto& effect : effects) {
        echeck(effect.issue == issue && effect.requester == static_cast<std::uint64_t>(::getpid()) &&
               writers.erase(effect.writer) == 1);
    }
    echeck(writers.empty());
}

void run_pair(const fs::path& root, bool locked) {
    initialize(root);
    auto first = spawn_executor(root, locked, 7);
    auto second = spawn_executor(root, locked, 7);
    const auto first_pid = static_cast<std::uint64_t>(first.process.pid);
    const auto second_pid = static_cast<std::uint64_t>(second.process.pid);
    echeck(first_pid != second_pid);
    expect_stage(first, 7, StageType::ready);
    expect_stage(second, 7, StageType::ready);
    send_stage(first.control, 7);
    send_stage(second.control, 7);
    const auto left = read_stage(first, 7);
    const auto right = read_stage(second, 7);

    if (!locked) {
        // Both readers have already observed the empty ledger.
        echeck(left == StageType::checked && right == StageType::checked);
        for (auto stage : {StageType::attempted, StageType::done}) {
            send_stage(first.control, 7);
            send_stage(second.control, 7);
            expect_stage(first, 7, stage);
            expect_stage(second, 7, stage);
        }
        send_stage(first.control, 7);
        send_stage(second.control, 7);
        completed(first, 7, Type::allow);
        completed(second, 7, Type::allow);
        verify_effects(root, 7, {first_pid, second_pid});
        const auto entries = read_journal(root, true);
        echeck(entries.size() == 6);
        for (auto pid : {first_pid, second_pid}) {
            std::vector<Phase> phases;
            for (const auto& entry : entries) {
                echeck(entry.issue == 7);
                if (entry.writer == pid) phases.push_back(entry.phase);
            }
            echeck(phases == std::vector<Phase>{Phase::attempted, Phase::done, Phase::acked});
        }
        return;
    }

    // Wait for observed EWOULDBLOCK, not an assumption about scheduling.
    echeck((left == StageType::checked && right == StageType::waiting) ||
           (right == StageType::checked && left == StageType::waiting));
    auto& owner = left == StageType::checked ? first : second;
    auto& contender = left == StageType::checked ? second : first;
    const auto writer = static_cast<std::uint64_t>(owner.process.pid);
    echeck(!nonblock_lock(root));
    echeck(read_journal(root).empty());
    advance(owner, 7, StageType::attempted);
    echeck(!nonblock_lock(root));
    echeck(latest_phase(read_journal(root), 7) == Phase::attempted && read_effects(root).empty());
    advance(owner, 7, StageType::done);
    echeck(!nonblock_lock(root));
    echeck(latest_phase(read_journal(root), 7) == Phase::done);
    send_stage(owner.control, 7);
    completed(owner, 7, Type::allow);
    expect_stage(contender, 7, StageType::checked);
    advance(contender, 7, StageType::denied);
    completed(contender, 7, Type::deny);
    echeck(nonblock_lock(root));
    verify_effects(root, 7, {writer});
    const auto entries = read_journal(root);
    echeck(entries.size() == 3 && latest_phase(entries, 7) == Phase::acked);
    for (const auto& entry : entries) echeck(entry.issue == 7 && entry.writer == writer);
}

Executor begin(const fs::path& root, std::uint64_t issue) {
    auto owner = spawn_executor(root, true, issue);
    expect_stage(owner, issue, StageType::ready);
    advance(owner, issue, StageType::checked);
    return owner;
}

std::string bytes(const fs::path& file) {
    std::ifstream input(file, std::ios::binary);
    check(input.good());
    return {std::istreambuf_iterator<char>(input), std::istreambuf_iterator<char>()};
}

void interrupted(const fs::path& root, bool lose_reply) {
    initialize(root);
    auto owner = begin(root, 7);
    const auto pid = static_cast<std::uint64_t>(owner.process.pid);
    advance(owner, 7, StageType::attempted);
    echeck(!nonblock_lock(root));
    if (lose_reply) {
        advance(owner, 7, StageType::done);
        check(::close(owner.result) == 0);
        owner.result = -1;
        send_stage(owner.control, 7);
        echeck(exited_with(owner.process.wait(), broken_pipe));
    } else {
        check(::kill(owner.process.pid, SIGKILL) == 0);
        echeck(killed_with(owner.process.wait(), SIGKILL));
        echeck(!read_value<Message>(owner.result));
    }
    close_executor(owner);
    echeck(nonblock_lock(root));
    const auto journal = root / "journal.log";
    const auto initial = bytes(journal);
    const auto entries = read_journal(root);
    echeck(entries.size() == (lose_reply ? 2U : 1U));
    echeck(latest_phase(entries, 7) == (lose_reply ? Phase::done : Phase::attempted));
    for (const auto& entry : entries) echeck(entry.issue == 7 && entry.writer == pid);
    std::set<std::uint64_t> expected;
    if (lose_reply) expected.insert(pid);
    verify_effects(root, 7, expected);

    auto retry = begin(root, 7);
    advance(retry, 7, StageType::denied);
    completed(retry, 7, Type::deny);
    echeck(bytes(journal) == initial);
    verify_effects(root, 7, expected);

    auto fresh = begin(root, 8);
    const auto fresh_pid = static_cast<std::uint64_t>(fresh.process.pid);
    advance(fresh, 8, StageType::attempted);
    advance(fresh, 8, StageType::done);
    send_stage(fresh.control, 8);
    completed(fresh, 8, Type::allow);
    const auto final = read_journal(root);
    echeck(bytes(journal).compare(0, initial.size(), initial) == 0 && final.size() == entries.size() + 3);
    echeck(latest_phase(final, 8) == Phase::acked && final.back().writer == fresh_pid);
    const auto effects = read_effects(root);
    echeck(effects.size() == expected.size() + 1);
    if (lose_reply) echeck(effects.front().issue == 7 && effects.front().writer == pid);
    echeck(effects.back().issue == 8 && effects.back().writer == fresh_pid &&
           effects.back().requester == static_cast<std::uint64_t>(::getpid()));
}

void unavailable_history(const fs::path& root) {
    initialize(root);
    const auto journal = root / "journal.log";
    const auto fail_closed = [&] {
        auto executor = spawn_executor(root, true, 7);
        expect_stage(executor, 7, StageType::ready);
        send_stage(executor.control, 7);
        // Keep both channels open through the journal read. IPC failure is distinct.
        echeck(!read_value<Stage>(executor.control));
        echeck(!read_value<Message>(executor.result));
        echeck(exited_with(executor.process.wait(), journal_error));
        close_executor(executor);
        echeck(nonblock_lock(root) && read_effects(root).empty());
    };
    fs::remove(journal);
    fail_closed();
    echeck(!fs::exists(journal));
    for (const auto* data : {"", "W37\n7 1 43", "W37\n7 1 43\n7 2", "W37\n7 1 43\n7 1 43\n",
                             "W37\n7 1 43\n7 2 44\n", "W37\n7 1 43\n7 3 43\n"}) {
        persist(journal, O_CREAT | O_TRUNC, data);
        fail_closed();
        echeck(bytes(journal) == data);
    }
}
} // namespace

int main(int argc, char** argv) try {
    if (argc != 2) return 2;
    ::signal(SIGPIPE, SIG_IGN);
    alarm(30);
    const auto root = fs::path(argv[1]) /
        ("snapshot-exclusive-" + std::to_string(std::chrono::steady_clock::now().time_since_epoch().count()) +
         "-" + std::to_string(::getpid()));
    check(fs::create_directories(root));
    run_pair(root / "race", false);
    run_pair(root / "exclusive", true);
    interrupted(root / "death", false);
    interrupted(root / "lost-reply", true);
    unavailable_history(root / "invalid-ledger");
    std::cout << "PASS " << checks << " snapshot/exclusive checks, real processes and flock, no live admission\n";
    return 0;
} catch (const std::exception& error) {
    std::cerr << "FAIL " << error.what() << '\n';
    return 1;
} catch (const PipeClosed&) {
    std::cerr << "FAIL unexpected closed channel\n";
    return 1;
}
