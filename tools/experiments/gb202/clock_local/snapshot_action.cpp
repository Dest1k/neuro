// SPDX-License-Identifier: MIT
// Model one inherited admission and two post-allow continuations.
#include <algorithm>
#include <array>
#include <cerrno>
#include <chrono>
#include <csignal>
#include <cstdint>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <optional>
#include <poll.h>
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
constexpr std::uint64_t work_issue = 7;
enum class Mode { local_action, external_action };
enum class Fault {
    none,
    reverse_order,
    deny_admit,
    revoke_after_allow,
    expire_after_allow,
    lose_observer_after_allow,
    drop_ack,
};
enum class Type : std::uint32_t { admit = 1, execute = 2, allow = 3, deny = 4, after_allow = 5 };
struct Message { Type type; std::uint64_t issue; std::uint64_t sender; };
struct ExecutorReport {
    std::uint64_t admit_requests = 0;
    std::uint64_t after_allow_notices = 0;
    std::uint64_t unique_decisions = 0;
    std::uint64_t execute_requests = 0;
    std::uint64_t effects = 0;
    std::uint64_t acks = 0;
    int phase = 1;
};
struct CaseResult {
    ExecutorReport report;
    int children = 0;
    std::array<pid_t, 2> child_pids{};
    std::array<int, 2> child_codes{};
    std::vector<std::uint64_t> effect_requesters;
};

int checks = 0;
void check(bool condition) { if (!condition) throw std::runtime_error("snapshot action fixture"); }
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
    // A timeout cannot stand in for peer closure in the lost-ACK case.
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
    for (int attempt = 0; attempt < 2000; ++attempt) {
        const pid_t done = ::waitpid(pid, &status, WNOHANG);
        if (done == pid) {
            if (WIFEXITED(status)) return WEXITSTATUS(status);
            if (WIFSIGNALED(status)) return 128 + WTERMSIG(status);
            throw std::runtime_error("unexpected process status");
        }
        if (done < 0 && errno == EINTR) continue;
        check(done == 0);
        std::this_thread::sleep_for(std::chrono::milliseconds(1));
    }
    throw std::runtime_error("process timeout");
}
struct Child {
    pid_t pid = -1;
    Child() = default;
    Child(const Child&) = delete;
    Child& operator=(const Child&) = delete;
    ~Child() {
        if (pid <= 0) return;
        ::kill(pid, SIGKILL);
        while (::waitpid(pid, nullptr, 0) < 0 && errno == EINTR) {}
    }
    int wait() {
        const int result = wait_for(pid);
        pid = -1;
        return result;
    }
};

void write_effect(const fs::path& root, std::uint64_t requester) {
    const auto directory = root / "effects";
    fs::create_directories(directory);
    const auto path = directory / ("effect-" + std::to_string(requester) + ".log");
    int fd;
    do { fd = ::open(path.c_str(), O_WRONLY | O_CREAT | O_EXCL, 0600); } while (fd < 0 && errno == EINTR);
    check(fd >= 0);
    try {
        const std::string record = std::to_string(work_issue) + " " + std::to_string(requester) +
                                   " " + std::to_string(::getpid()) + "\n";
        write_all(fd, record.data(), record.size());
        check(::fsync(fd) == 0);
    } catch (...) {
        ::close(fd);
        throw;
    }
    check(::close(fd) == 0);
}
std::vector<std::uint64_t> effect_requesters(const fs::path& root, Mode mode, pid_t executor_pid) {
    std::vector<std::uint64_t> result;
    const auto directory = root / "effects";
    if (!fs::exists(directory)) return result;
    for (const auto& entry : fs::directory_iterator(directory)) {
        check(entry.is_regular_file());
        std::ifstream input(entry.path());
        std::uint64_t issue = 0, requester = 0, actor = 0;
        check(bool(input >> issue >> requester >> actor));
        check(issue == work_issue && requester > 0);
        check(entry.path().filename() == "effect-" + std::to_string(requester) + ".log");
        check(actor == (mode == Mode::local_action ? requester : static_cast<std::uint64_t>(executor_pid)));
        std::string extra;
        check(!(input >> extra) && input.eof() && !input.bad());
        result.push_back(requester);
    }
    std::sort(result.begin(), result.end());
    return result;
}

ExecutorReport executor_main(int admission, std::array<int, 2> execute, const fs::path& root,
                             Mode mode, Fault fault) {
    ExecutorReport report;
    bool healthy = true;
    bool revoked = fault == Fault::deny_admit;
    bool expired = false;
    const auto request = read_value<Message>(admission);
    check(request && request->type == Type::admit && request->issue == work_issue);
    ++report.admit_requests;
    const bool allowed = healthy && !revoked && !expired && report.phase == 1;
    if (allowed) ++report.unique_decisions;
    write_value(admission, Message{allowed ? Type::allow : Type::deny, work_issue, static_cast<std::uint64_t>(::getpid())});
    if (!allowed) return report;

    const auto notice = read_value<Message>(admission);
    check(notice && notice->type == Type::after_allow && notice->issue == work_issue);
    ++report.after_allow_notices;
    ::close(admission);
    if (fault == Fault::revoke_after_allow) revoked = true;
    if (fault == Fault::expire_after_allow) expired = true;
    if (fault == Fault::lose_observer_after_allow) healthy = false;
    if (mode == Mode::local_action) return report;

    for (int position = 0; position < 2; ++position) {
        const int index = fault == Fault::reverse_order ? 1 - position : position;
        const auto action = read_value<Message>(execute[index]);
        check(action && action->type == Type::execute && action->issue == work_issue && action->sender > 0);
        ++report.execute_requests;
        const bool current = healthy && !revoked && !expired && report.phase == 1;
        if (!current) {
            write_value(execute[index], Message{Type::deny, work_issue, static_cast<std::uint64_t>(::getpid())});
            ::close(execute[index]);
            continue;
        }
        write_effect(root, action->sender);
        ++report.effects;
        report.phase = 2;
        if (fault != Fault::drop_ack) {
            write_value(execute[index], Message{Type::allow, work_issue, static_cast<std::uint64_t>(::getpid())});
            ++report.acks;
            report.phase = 3;
        }
        ::close(execute[index]);
    }
    return report;
}

CaseResult run_case(const fs::path& root, Mode mode, Fault fault) {
    fs::create_directories(root);
    int admission[2], first_execute[2], second_execute[2], report_pipe[2];
    check(::socketpair(AF_UNIX, SOCK_STREAM, 0, admission) == 0);
    check(::socketpair(AF_UNIX, SOCK_STREAM, 0, first_execute) == 0);
    check(::socketpair(AF_UNIX, SOCK_STREAM, 0, second_execute) == 0);
    check(::pipe(report_pipe) == 0);

    Child executor;
    const pid_t executor_pid = ::fork();
    check(executor_pid >= 0);
    if (executor_pid == 0) {
        ::close(admission[0]);
        ::close(first_execute[0]);
        ::close(second_execute[0]);
        ::close(report_pipe[0]);
        try {
            const auto report = executor_main(admission[1], {first_execute[1], second_execute[1]}, root, mode, fault);
            write_value(report_pipe[1], report);
            _exit(0);
        } catch (...) {
            _exit(90);
        }
    }
    executor.pid = executor_pid;
    ::close(admission[1]);
    ::close(first_execute[1]);
    ::close(second_execute[1]);
    ::close(report_pipe[1]);
    std::array<int, 2> execute{first_execute[0], second_execute[0]};
    std::array<Child, 2> branches;
    CaseResult result;

    write_value(admission[0], Message{Type::admit, work_issue, static_cast<std::uint64_t>(::getpid())});
    const auto decision = read_value<Message>(admission[0]);
    check(decision && decision->issue == work_issue &&
          decision->sender == static_cast<std::uint64_t>(executor_pid));
    if (decision->type == Type::deny) {
        ::close(admission[0]);
        ::close(execute[0]);
        ::close(execute[1]);
        const auto report = read_value<ExecutorReport>(report_pipe[0]);
        check(report && executor.wait() == 0);
        result.report = *report;
        ::close(report_pipe[0]);
        result.effect_requesters = effect_requesters(root, mode, executor_pid);
        return result;
    }
    check(decision->type == Type::allow);

    write_value(admission[0], Message{Type::after_allow, work_issue, static_cast<std::uint64_t>(::getpid())});
    ::close(admission[0]);
    for (int index = 0; index < 2; ++index) {
        const pid_t branch = ::fork();
        check(branch >= 0);
        if (branch == 0) {
            ::close(report_pipe[0]);
            ::close(execute[1 - index]);
            int rc = 90;
            try {
                if (mode == Mode::local_action) {
                    write_effect(root, static_cast<std::uint64_t>(::getpid()));
                    rc = 0;
                } else {
                    write_value(execute[index], Message{Type::execute, work_issue,
                                                       static_cast<std::uint64_t>(::getpid())});
                    const auto ack = read_value<Message>(execute[index]);
                    if (ack) check(ack->sender == static_cast<std::uint64_t>(executor_pid));
                    if (!ack) rc = 3;
                    else if (ack->type == Type::allow && ack->issue == work_issue) rc = 0;
                    else if (ack->type == Type::deny && ack->issue == work_issue) rc = 2;
                }
            } catch (...) {
                rc = 90;
            }
            ::close(execute[index]);
            _exit(rc);
        }
        branches[index].pid = branch;
        result.child_pids[result.children] = branch;
        ++result.children;
    }
    ::close(execute[0]);
    ::close(execute[1]);
    for (int index = 0; index < 2; ++index) result.child_codes[index] = branches[index].wait();

    const auto report = read_value<ExecutorReport>(report_pipe[0]);
    check(report && executor.wait() == 0);
    result.report = *report;
    ::close(report_pipe[0]);
    result.effect_requesters = effect_requesters(root, mode, executor_pid);
    return result;
}

void expect_two_children(const CaseResult& result, int first_code, int second_code) {
    echeck(result.children == 2 && result.child_pids[0] > 0 && result.child_pids[1] > 0 &&
           result.child_pids[0] != result.child_pids[1]);
    echeck(result.child_codes[0] == first_code && result.child_codes[1] == second_code);
}
std::vector<std::uint64_t> branch_requesters(const CaseResult& result) {
    std::vector<std::uint64_t> expected{static_cast<std::uint64_t>(result.child_pids[0]),
                                       static_cast<std::uint64_t>(result.child_pids[1])};
    std::sort(expected.begin(), expected.end());
    return expected;
}
void expect_early_block(const fs::path& root, Fault fault) {
    const auto result = run_case(root, Mode::external_action, fault);
    echeck(result.report.admit_requests == 1 && result.report.after_allow_notices == 1 &&
           result.report.unique_decisions == 1 && result.report.execute_requests == 2 &&
           result.report.effects == 0 && result.report.acks == 0 && result.report.phase == 1);
    expect_two_children(result, 2, 2);
    echeck(result.effect_requesters.empty());
}
} // namespace

int main(int argc, char** argv) {
    if (argc != 2) return 2;
    ::signal(SIGPIPE, SIG_IGN);
    alarm(20);
    const auto root = fs::path(argv[1]) /
        ("snapshot-action-" + std::to_string(std::chrono::steady_clock::now().time_since_epoch().count()) +
         "-" + std::to_string(::getpid()));

    const auto negative = run_case(root / "negative", Mode::local_action, Fault::none);
    echeck(negative.report.admit_requests == 1 && negative.report.after_allow_notices == 1 &&
           negative.report.unique_decisions == 1 && negative.report.execute_requests == 0 &&
           negative.report.effects == 0);
    expect_two_children(negative, 0, 0);
    echeck(negative.effect_requesters == branch_requesters(negative));

    const auto denied = run_case(root / "denied", Mode::local_action, Fault::deny_admit);
    echeck(denied.report.admit_requests == 1 && denied.report.after_allow_notices == 0 &&
           denied.report.unique_decisions == 0 && denied.report.execute_requests == 0 &&
           denied.report.effects == 0);
    echeck(denied.children == 0 && denied.effect_requesters.empty());

    for (const bool reverse : {false, true}) {
        const auto positive = run_case(root / (reverse ? "reversed" : "positive"), Mode::external_action,
                                       reverse ? Fault::reverse_order : Fault::none);
        echeck(positive.report.admit_requests == 1 && positive.report.after_allow_notices == 1 &&
               positive.report.unique_decisions == 1 && positive.report.execute_requests == 2 &&
               positive.report.effects == 1 && positive.report.acks == 1 && positive.report.phase == 3);
        expect_two_children(positive, reverse ? 2 : 0, reverse ? 0 : 2);
        const auto winner = static_cast<std::uint64_t>(positive.child_pids[reverse ? 1 : 0]);
        echeck(positive.effect_requesters == std::vector<std::uint64_t>{winner});
    }

    expect_early_block(root / "revoke-after-allow", Fault::revoke_after_allow);
    expect_early_block(root / "expire-after-allow", Fault::expire_after_allow);
    expect_early_block(root / "lost-observer-after-allow", Fault::lose_observer_after_allow);

    const auto lost_ack = run_case(root / "lost-ack", Mode::external_action, Fault::drop_ack);
    echeck(lost_ack.report.admit_requests == 1 && lost_ack.report.after_allow_notices == 1 &&
           lost_ack.report.unique_decisions == 1 && lost_ack.report.execute_requests == 2 &&
           lost_ack.report.effects == 1 && lost_ack.report.acks == 0 && lost_ack.report.phase == 2);
    expect_two_children(lost_ack, 3, 2);
    echeck(lost_ack.effect_requesters ==
           std::vector<std::uint64_t>{static_cast<std::uint64_t>(lost_ack.child_pids[0])});

    std::cout << "PASS " << checks << " snapshot/action checks, one ADMIT, no live admission\n";
}
