// SPDX-License-Identifier: MIT
// Kill and restart an external executor around durable attempt and action records.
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
#include <thread>
#include <vector>
#include <sys/socket.h>
#include <sys/wait.h>
#include <fcntl.h>
#include <unistd.h>

namespace {
namespace fs = std::filesystem;
enum class Type : std::uint32_t { execute = 1, allow = 2, deny = 3 };
enum class StageType : std::uint32_t { attempted = 1, done = 2, resume = 3 };
enum class Phase : std::uint32_t { attempted = 1, done = 2, acked = 3 };
enum class Plan { complete, kill_after_attempt, kill_after_done, timeout_after_attempt };
enum class ResponseKind { unset, message, eof, timeout };
struct Message { Type type; std::uint64_t issue; std::uint64_t sender; };
struct Stage { StageType type; std::uint64_t issue; std::uint64_t writer; };
struct JournalEntry { std::uint64_t issue; Phase phase; std::uint64_t writer; };
struct EffectRecord { std::uint64_t issue; std::uint64_t requester; std::uint64_t writer; };
struct Response { ResponseKind kind = ResponseKind::unset; std::optional<Message> message; };
struct RunOutcome { Response response; int status = -1; pid_t writer = -1; };

int checks = 0;
void check(bool condition, int line = __builtin_LINE()) {
    if (!condition) throw std::runtime_error("snapshot restart fixture line " + std::to_string(line));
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
    do { ready = ::poll(&input, 1, 2000); } while (ready < 0 && errno == EINTR);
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
Response read_response(int fd, int timeout_ms) {
    Response result;
    pollfd input{fd, POLLIN, 0};
    int ready;
    do { ready = ::poll(&input, 1, timeout_ms); } while (ready < 0 && errno == EINTR);
    if (ready == 0) {
        result.kind = ResponseKind::timeout;
        return result;
    }
    check(ready > 0);
    Message value;
    auto* data = reinterpret_cast<char*>(&value);
    std::size_t done = 0;
    while (done < sizeof value) {
        const auto n = ::read(fd, data + done, sizeof value - done);
        if (n < 0 && errno == EINTR) continue;
        if (n == 0) {
            check(done == 0);
            result.kind = ResponseKind::eof;
            return result;
        }
        check(n > 0);
        done += static_cast<std::size_t>(n);
    }
    result.kind = ResponseKind::message;
    result.message = value;
    return result;
}

int wait_for(pid_t pid) {
    int status = 0;
    for (int attempt = 0; attempt < 2000; ++attempt) {
        const pid_t done = ::waitpid(pid, &status, WNOHANG);
        if (done == pid) return status;
        if (done < 0 && errno == EINTR) continue;
        check(done == 0);
        std::this_thread::sleep_for(std::chrono::milliseconds(1));
    }
    throw std::runtime_error("process timeout");
}
struct Process {
    pid_t pid = -1;
    Process() = default;
    Process(const Process&) = delete;
    Process& operator=(const Process&) = delete;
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
// Only the parent creates a new fixture. A restarted child may never recreate a missing ledger.
void initialize(const fs::path& root) {
    check(fs::create_directory(root));
    persist(root / "journal.log", O_CREAT | O_EXCL, "W28\n");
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
    std::string line;
    check(std::getline(input, line) && !input.eof() && line == "W28");
    std::map<std::uint64_t, JournalEntry> previous;
    while (std::getline(input, line)) {
        check(!input.eof());  // reject a torn last record, even if its numbers parse
        std::istringstream row(line);
        std::uint64_t issue, writer;
        std::uint32_t phase;
        check(bool(row >> issue >> phase >> writer));
        check(issue > 0 && writer > 0 && line == fields(issue, phase, writer));
        const auto prior = previous.find(issue);
        if (prior == previous.end()) {
            check(phase == static_cast<std::uint32_t>(Phase::attempted));
        } else {
            check(prior->second.writer == writer && phase <= static_cast<std::uint32_t>(Phase::acked));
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

void executor_main(const fs::path& root, int client, int control) {
    const auto request = read_value<Message>(client);
    check(request && request->type == Type::execute && request->issue > 0 && request->sender > 0);
    const auto entries = read_journal(root);
    if (latest_phase(entries, request->issue)) {
        write_value(client, Message{Type::deny, request->issue, static_cast<std::uint64_t>(::getpid())});
        return;
    }

    append_journal(root, request->issue, Phase::attempted);
    write_value(control, Stage{StageType::attempted, request->issue, static_cast<std::uint64_t>(::getpid())});
    auto resume = read_value<Stage>(control);
    check(resume && resume->type == StageType::resume && resume->issue == request->issue);

    write_effect(root, request->issue, request->sender);
    append_journal(root, request->issue, Phase::done);
    write_value(control, Stage{StageType::done, request->issue, static_cast<std::uint64_t>(::getpid())});
    resume = read_value<Stage>(control);
    check(resume && resume->type == StageType::resume && resume->issue == request->issue);

    write_value(client, Message{Type::allow, request->issue, static_cast<std::uint64_t>(::getpid())});
    append_journal(root, request->issue, Phase::acked);
}

void spawn_executor(const fs::path& root, int& client, int& control, Process& process) {
    int client_pair[2], control_pair[2];
    check(::socketpair(AF_UNIX, SOCK_STREAM, 0, client_pair) == 0);
    check(::socketpair(AF_UNIX, SOCK_STREAM, 0, control_pair) == 0);
    const pid_t pid = ::fork();
    check(pid >= 0);
    if (pid == 0) {
        ::close(client_pair[0]);
        ::close(control_pair[0]);
        try {
            executor_main(root, client_pair[1], control_pair[1]);
            _exit(0);
        } catch (...) {
            _exit(90);
        }
    }
    ::close(client_pair[1]);
    ::close(control_pair[1]);
    client = client_pair[0];
    control = control_pair[0];
    process.pid = pid;
}
void send_execute(int client, std::uint64_t issue) {
    write_value(client, Message{Type::execute, issue, static_cast<std::uint64_t>(::getpid())});
}
void expect_stage(int control, StageType type, std::uint64_t issue, pid_t writer) {
    const auto stage = read_value<Stage>(control);
    check(stage && stage->type == type && stage->issue == issue && stage->writer == static_cast<std::uint64_t>(writer));
}
void send_resume(int control, std::uint64_t issue) {
    write_value(control, Stage{StageType::resume, issue, static_cast<std::uint64_t>(::getpid())});
}
void kill_executor(Process& process, RunOutcome& outcome) {
    check(process.pid > 0 && ::kill(process.pid, SIGKILL) == 0);
    outcome.status = process.wait();
}

RunOutcome execute_new(const fs::path& root, std::uint64_t issue, Plan plan) {
    int client, control;
    Process process;
    spawn_executor(root, client, control, process);
    RunOutcome outcome;
    outcome.writer = process.pid;
    send_execute(client, issue);
    expect_stage(control, StageType::attempted, issue, outcome.writer);

    if (plan == Plan::kill_after_attempt || plan == Plan::timeout_after_attempt) {
        if (plan == Plan::timeout_after_attempt) outcome.response = read_response(client, 50);
        kill_executor(process, outcome);
        if (plan == Plan::kill_after_attempt) outcome.response = read_response(client, 2000);
        ::close(client);
        ::close(control);
        return outcome;
    }

    send_resume(control, issue);
    expect_stage(control, StageType::done, issue, outcome.writer);
    if (plan == Plan::kill_after_done) {
        kill_executor(process, outcome);
        outcome.response = read_response(client, 2000);
        ::close(client);
        ::close(control);
        return outcome;
    }

    check(plan == Plan::complete);
    send_resume(control, issue);
    outcome.response = read_response(client, 2000);
    outcome.status = process.wait();
    ::close(client);
    ::close(control);
    return outcome;
}
RunOutcome retry_existing(const fs::path& root, std::uint64_t issue) {
    int client, control;
    Process process;
    spawn_executor(root, client, control, process);
    RunOutcome outcome;
    outcome.writer = process.pid;
    send_execute(client, issue);
    outcome.response = read_response(client, 2000);
    outcome.status = process.wait();
    ::close(client);
    ::close(control);
    return outcome;
}
bool response_is(const RunOutcome& outcome, Type type, std::uint64_t issue) {
    return outcome.response.kind == ResponseKind::message && outcome.response.message &&
           outcome.response.message->type == type && outcome.response.message->issue == issue &&
           outcome.response.message->sender == static_cast<std::uint64_t>(outcome.writer);
}

void before_action(const fs::path& root, Plan plan) {
    initialize(root);
    const auto first = execute_new(root, 7, plan);
    const auto expected = plan == Plan::timeout_after_attempt ? ResponseKind::timeout : ResponseKind::eof;
    echeck(first.response.kind == expected);
    echeck(killed_with(first.status, SIGKILL));
    echeck(read_effects(root).empty());
    const auto initial_journal = read_journal(root);
    echeck(initial_journal.size() == 1 && initial_journal[0].issue == 7 &&
           initial_journal[0].phase == Phase::attempted &&
           initial_journal[0].writer == static_cast<std::uint64_t>(first.writer));

    const auto retry = retry_existing(root, 7);
    echeck(response_is(retry, Type::deny, 7));
    echeck(exited_with(retry.status, 0));
    echeck(read_effects(root).empty() && read_journal(root).size() == 1);

    const auto independent = execute_new(root, 8, Plan::complete);
    echeck(response_is(independent, Type::allow, 8));
    echeck(exited_with(independent.status, 0));
    const auto effects = read_effects(root);
    echeck(effects.size() == 1 && effects[0].issue == 8 &&
           effects[0].requester == static_cast<std::uint64_t>(::getpid()) &&
           effects[0].writer == static_cast<std::uint64_t>(independent.writer));
    const auto final_journal = read_journal(root);
    echeck(final_journal.size() == initial_journal.size() + 3 &&
           final_journal.front().writer == static_cast<std::uint64_t>(first.writer) &&
           final_journal.front().issue == 7 && final_journal[initial_journal.size()].issue == 8);
    echeck(final_journal.size() == 4 && latest_phase(final_journal, 7) == Phase::attempted &&
           latest_phase(final_journal, 8) == Phase::acked &&
           final_journal.back().writer == static_cast<std::uint64_t>(independent.writer));
}

void before_ack(const fs::path& root) {
    initialize(root);
    const auto first = execute_new(root, 7, Plan::kill_after_done);
    echeck(first.response.kind == ResponseKind::eof);
    echeck(killed_with(first.status, SIGKILL));
    const auto initial_effects = read_effects(root);
    echeck(initial_effects.size() == 1 && initial_effects[0].issue == 7 &&
           initial_effects[0].requester == static_cast<std::uint64_t>(::getpid()) &&
           initial_effects[0].writer == static_cast<std::uint64_t>(first.writer));
    const auto initial_journal = read_journal(root);
    echeck(initial_journal.size() == 2 && latest_phase(initial_journal, 7) == Phase::done &&
           initial_journal[0].writer == static_cast<std::uint64_t>(first.writer) &&
           initial_journal[1].writer == static_cast<std::uint64_t>(first.writer));

    const auto retry = retry_existing(root, 7);
    echeck(response_is(retry, Type::deny, 7));
    echeck(exited_with(retry.status, 0));
    echeck(read_effects(root).size() == 1 && read_journal(root).size() == 2);

    const auto independent = execute_new(root, 8, Plan::complete);
    echeck(response_is(independent, Type::allow, 8));
    echeck(exited_with(independent.status, 0));
    const auto effects = read_effects(root);
    echeck(effects.size() == 2 && effects[0].issue == 7 && effects[1].issue == 8 &&
           effects[0].writer == static_cast<std::uint64_t>(first.writer) &&
           effects[1].writer == static_cast<std::uint64_t>(independent.writer) &&
           effects[0].requester == static_cast<std::uint64_t>(::getpid()) &&
           effects[1].requester == static_cast<std::uint64_t>(::getpid()));
    const auto final_journal = read_journal(root);
    echeck(final_journal.size() == initial_journal.size() + 3 &&
           final_journal.front().writer == static_cast<std::uint64_t>(first.writer) &&
           final_journal.front().issue == 7 && final_journal[initial_journal.size()].issue == 8);
    echeck(final_journal.size() == 5 && latest_phase(final_journal, 7) == Phase::done &&
           latest_phase(final_journal, 8) == Phase::acked &&
           final_journal.back().writer == static_cast<std::uint64_t>(independent.writer));
}
void unavailable_history(const fs::path& root) {
    initialize(root);
    const auto journal = root / "journal.log";
    const auto fail_closed = [&] {
        const auto outcome = retry_existing(root, 7);
        echeck(outcome.response.kind == ResponseKind::eof && exited_with(outcome.status, 90));
        echeck(read_effects(root).empty());
    };
    fs::remove(journal);
    fail_closed();
    echeck(!fs::exists(journal));
    for (const auto* data : {"", "W28\n7 1 43", "W28\n7 1 43\n7 2", "W28\n7 1 43\n7 2 44\n"}) {
        persist(journal, O_CREAT | O_TRUNC, data);
        fail_closed();
        echeck(fs::file_size(journal) == std::string(data).size());
    }
}
} // namespace

int main(int argc, char** argv) {
    if (argc != 2) return 2;
    ::signal(SIGPIPE, SIG_IGN);
    alarm(20);
    const auto root = fs::path(argv[1]) /
        ("snapshot-restart-" + std::to_string(std::chrono::steady_clock::now().time_since_epoch().count()) +
         "-" + std::to_string(::getpid()));
    fs::create_directories(root);
    before_action(root / "eof-before-action", Plan::kill_after_attempt);
    before_ack(root / "eof-before-ack");
    before_action(root / "timeout-before-action", Plan::timeout_after_attempt);
    unavailable_history(root / "invalid-ledger");
    std::cout << "PASS " << checks << " snapshot/restart checks, real SIGKILL, no live admission\n";
}
