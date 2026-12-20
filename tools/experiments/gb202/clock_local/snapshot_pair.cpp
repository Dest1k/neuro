// SPDX-License-Identifier: MIT
// Two independently restored clients share a single external consume history.
#include "snapshot_fixture.hpp"

namespace {
constexpr int owner_unavailable = 93;
constexpr int send_failed = 94;
enum class StageType : std::uint32_t { ready, contended, checked, attempted, done, denied };
struct Stage { StageType type; std::uint64_t issue; std::uint64_t writer; };

bool nonblock_lock(const fs::path& root) {
    const int fd = ::open((root / "owner.lock").c_str(), O_RDWR);
    check(fd >= 0);
    const int rc = ::flock(fd, LOCK_EX | LOCK_NB);
    if (rc != 0) check(errno == EWOULDBLOCK);
    check(::close(fd) == 0);
    return rc == 0;
}

void executor_main(const fs::path& client, const fs::path& external, bool locked,
                   bool contend, int control, int result, std::uint64_t issue) {
    const auto pid = static_cast<std::uint64_t>(::getpid());
    const auto stage = [&](StageType type) { write_value(control, Stage{type, issue, pid}); };
    const auto advance = [&]() {
        const auto request = read_value<Message>(control);
        check(request && request->type == Type::execute && request->issue == issue &&
              request->sender == static_cast<std::uint64_t>(::getppid()));
        return request->sender;
    };
    stage(StageType::ready);
    const auto requester = advance();
    LocalLock local(client);
    std::optional<LocalLock> shared;
    if (locked) {
        if (contend) {
            check(!nonblock_lock(external));
            stage(StageType::contended);
        }
        try {
            shared.emplace(external);
        } catch (const std::runtime_error&) {
            _exit(owner_unavailable);
        }
    }
    const auto client_entries = read_journal(client);
    std::vector<JournalEntry> external_entries;
    try {
        external_entries = read_journal(external);
    } catch (const UnavailableJournal&) {
        _exit(external_unavailable);
    } catch (const std::runtime_error&) {
        _exit(external_invalid);
    }
    stage(StageType::checked);
    advance();
    if (latest_phase(client_entries, issue) || latest_phase(external_entries, issue)) {
        stage(StageType::denied);
        write_value(result, Message{Type::deny, issue, pid});
        return;
    }
    append_journal(client, issue, Phase::attempted);
    append_journal(external, issue, Phase::attempted);
    stage(StageType::attempted);
    advance();
    write_effect(external, issue, requester);
    append_journal(client, issue, Phase::done);
    append_journal(external, issue, Phase::done);
    stage(StageType::done);
    advance();
    try {
        write_value(result, Message{Type::allow, issue, pid});
    } catch (const std::runtime_error&) {
        _exit(send_failed);
    }
    // Same semantics as WITNESS38: sent successfully, receipt checked separately.
    append_journal(client, issue, Phase::acked);
    append_journal(external, issue, Phase::acked);
}

struct Executor {
    Process process;
    int control = -1;
    int result = -1;
    std::uint64_t issue = 0;
    std::uint64_t pid() const { return static_cast<std::uint64_t>(process.pid); }
    void advance() const {
        write_value(control, Message{Type::execute, issue, static_cast<std::uint64_t>(::getpid())});
    }
    void expect(StageType type) const {
        const auto event = read_value<Stage>(control);
        echeck(event && event->type == type && event->issue == issue && event->writer == pid());
    }
    Outcome finish() {
        const auto writer = pid();
        const auto status = process.wait();
        echeck(!read_value<Stage>(control));
        const auto reply = read_value<Message>(result);
        echeck(!read_value<Message>(result));
        check(::close(control) == 0 && ::close(result) == 0);
        return {status, writer, reply};
    }
};

Executor spawn_executor(const fs::path& client, const fs::path& external, bool locked,
                        std::uint64_t issue, bool contend = false) {
    int control_pair[2], result_pair[2];
    check(::socketpair(AF_UNIX, SOCK_STREAM, 0, control_pair) == 0);
    check(::socketpair(AF_UNIX, SOCK_STREAM, 0, result_pair) == 0);
    Executor executor;
    executor.control = control_pair[0];
    executor.result = result_pair[0];
    executor.issue = issue;
    const pid_t pid = ::fork();
    check(pid >= 0);
    if (pid == 0) {
        ::close(control_pair[0]);
        ::close(result_pair[0]);
        try {
            executor_main(client, external, locked, contend, control_pair[1], result_pair[1], issue);
            _exit(0);
        } catch (...) {
            _exit(90);
        }
    }
    ::close(control_pair[1]);
    ::close(result_pair[1]);
    executor.process.pid = pid;
    executor.expect(StageType::ready);
    return executor;
}

void verify_response(const Outcome& outcome, Type type, std::uint64_t issue) {
    echeck(exited_with(outcome.status, 0) && outcome.response &&
           outcome.response->type == type && outcome.response->issue == issue &&
           outcome.response->sender == outcome.writer);
}
void initialize(const fs::path& root) {
    for (const auto* directory : {"client-a", "client-b", "external"}) {
        const auto path = root / directory;
        check(fs::create_directories(path));
        persist(path / "journal.log", O_CREAT | O_EXCL, "W38\n");
        persist(path / "owner.lock", O_CREAT | O_EXCL, "");
    }
    echeck(!fs::equivalent(root / "client-a/owner.lock", root / "client-b/owner.lock"));
}

constexpr auto initial = "W38\n";
std::string line(int issue, int phase, std::uint64_t writer) {
    return std::to_string(issue) + " " + std::to_string(phase) + " " + std::to_string(writer) + "\n";
}
std::string sequence(int issue, std::uint64_t writer) {
    return line(issue, 1, writer) + line(issue, 2, writer) + line(issue, 3, writer);
}
void effects(const fs::path& external, const std::map<std::uint64_t, std::uint64_t>& expected) {
    const auto records = read_effects(external);
    echeck(records.size() == expected.size());
    for (const auto& record : records) {
        const auto it = expected.find(record.writer);
        echeck(it != expected.end() && it->second == record.issue &&
               record.requester == static_cast<std::uint64_t>(::getpid()));
    }
}
void retry_denied(const fs::path& client, const fs::path& external) {
    auto retry = spawn_executor(client, external, true, 7);
    retry.advance();
    retry.expect(StageType::checked);
    retry.advance();
    retry.expect(StageType::denied);
    verify_response(retry.finish(), Type::deny, 7);
}
void run_pair(const fs::path& root, bool locked) {
    initialize(root);
    const auto a = root / "client-a";
    const auto b = root / "client-b";
    const auto external = root / "external";
    auto first = spawn_executor(a, external, locked, 7);
    auto second = spawn_executor(b, external, locked, 7, locked);
    const auto one = first.pid();
    const auto two = second.pid();
    echeck(one != two);
    first.advance();
    first.expect(StageType::checked);
    second.advance();
    if (!locked) {
        // Both readers have the same empty history before either can append.
        second.expect(StageType::checked);
        std::string history = initial;
        for (auto stage : {StageType::attempted, StageType::done}) {
            for (auto* child : {&first, &second}) {
                child->advance();
                child->expect(stage);
                history += line(7, stage == StageType::attempted ? 1 : 2, child->pid());
            }
        }
        for (auto* child : {&first, &second}) {
            history += line(7, 3, child->pid());
            child->advance();
            verify_response(child->finish(), Type::allow, 7);
        }
        effects(external, {{one, 7}, {two, 7}});
        echeck(bytes(external / "journal.log") == history);
        echeck(bytes(a / "journal.log") == initial + sequence(7, one));
        echeck(bytes(b / "journal.log") == initial + sequence(7, two));
        return;
    }
    second.expect(StageType::contended);
    echeck(!nonblock_lock(external));
    first.advance();
    first.expect(StageType::attempted);
    echeck(!nonblock_lock(external));
    echeck(bytes(external / "journal.log") == initial + line(7, 1, one));
    effects(external, {});
    first.advance();
    first.expect(StageType::done);
    echeck(!nonblock_lock(external));
    echeck(bytes(external / "journal.log") == initial + line(7, 1, one) + line(7, 2, one));
    effects(external, {{one, 7}});
    first.advance();
    verify_response(first.finish(), Type::allow, 7);
    second.expect(StageType::checked);
    second.advance();
    second.expect(StageType::denied);
    verify_response(second.finish(), Type::deny, 7);
    const auto history = initial + sequence(7, one);
    const auto unchanged = [&] {
        echeck(nonblock_lock(external));
        echeck(bytes(a / "journal.log") == history);
        echeck(bytes(b / "journal.log") == initial);
        echeck(bytes(external / "journal.log") == history);
        effects(external, {{one, 7}});
    };
    unchanged();
    // Client B has no local record of 7. Only the external history can deny it.
    retry_denied(b, external);
    unchanged();
    auto next = spawn_executor(b, external, true, 8);
    const auto third = next.pid();
    echeck(third != one && third != two);
    for (auto stage : {StageType::checked, StageType::attempted, StageType::done}) {
        next.advance();
        next.expect(stage);
    }
    next.advance();
    verify_response(next.finish(), Type::allow, 8);
    effects(external, {{one, 7}, {third, 8}});
    echeck(bytes(a / "journal.log") == history);
    echeck(bytes(b / "journal.log") == initial + sequence(8, third));
    echeck(bytes(external / "journal.log") == history + sequence(8, third));
}

void unavailable(const fs::path& root, int failure) {
    initialize(root);
    const auto external = root / "external";
    const auto lock = external / "owner.lock";
    const auto journal = external / "journal.log";
    const std::string invalid = "W38\n7 1 43\n7 1 43\n";
    if (failure == external_unavailable) check(fs::remove(journal));
    if (failure == owner_unavailable) check(fs::remove(lock));
    if (failure == external_invalid) persist(journal, O_TRUNC, invalid);
    auto first = spawn_executor(root / "client-a", external, true, 7);
    auto second = spawn_executor(root / "client-b", external, true, 7);
    first.advance();
    second.advance();
    // No further commands are legal. Even a regressed client that reaches
    // "checked" must see EOF instead of blocking the other one in flock.
    check(::shutdown(first.control, SHUT_WR) == 0);
    check(::shutdown(second.control, SHUT_WR) == 0);
    for (auto* child : {&first, &second}) {
        const auto outcome = child->finish();
        echeck(exited_with(outcome.status, failure) && !outcome.response);
    }
    effects(external, {});
    echeck(bytes(root / "client-a/journal.log") == initial);
    echeck(bytes(root / "client-b/journal.log") == initial);
    echeck(failure == owner_unavailable ? !fs::exists(lock) : nonblock_lock(external));
    if (failure == external_unavailable) echeck(!fs::exists(journal));
    else echeck(bytes(journal) == (failure == external_invalid ? invalid : initial));
}

void broken_reply(const fs::path& root) {
    initialize(root);
    const auto a = root / "client-a";
    const auto b = root / "client-b";
    const auto external = root / "external";
    auto child = spawn_executor(a, external, true, 7);
    for (auto stage : {StageType::checked, StageType::attempted, StageType::done}) {
        child.advance();
        child.expect(stage);
    }
    check(::shutdown(child.result, SHUT_RD) == 0);
    child.advance();
    const auto outcome = child.finish();
    echeck(exited_with(outcome.status, send_failed) && !outcome.response);
    const auto done = initial + line(7, 1, outcome.writer) + line(7, 2, outcome.writer);
    retry_denied(b, external);
    effects(external, {{outcome.writer, 7}});
    echeck(bytes(a / "journal.log") == done && bytes(external / "journal.log") == done);
    echeck(bytes(b / "journal.log") == initial);
}
} // namespace

int main(int argc, char** argv) try {
    if (argc != 2) return 2;
    ::signal(SIGPIPE, SIG_IGN);
    alarm(30);
    const auto root = fs::path(argv[1]) /
        ("snapshot-pair-" + std::to_string(std::chrono::steady_clock::now().time_since_epoch().count()) +
         "-" + std::to_string(::getpid()));
    check(fs::create_directories(root));
    run_pair(root / "race", false);
    run_pair(root / "exclusive", true);
    unavailable(root / "missing", external_unavailable);
    unavailable(root / "owner", owner_unavailable);
    unavailable(root / "invalid", external_invalid);
    broken_reply(root / "broken");
    std::cout << "PASS " << checks << " snapshot/pair checks, two restored clients and external flock, no live admission\n";
    return 0;
} catch (const std::exception& e) {
    std::cerr << "FAIL snapshot/pair: " << e.what() << '\n';
    return 1;
}
