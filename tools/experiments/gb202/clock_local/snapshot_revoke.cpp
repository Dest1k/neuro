// SPDX-License-Identifier: MIT
// Cooperative snapshot model. A persisted revoke is checked at one specific barrier.
#include "snapshot_fixture.hpp"

namespace {
struct InvalidRevoke {};
constexpr int unexpected_failure = 90;
constexpr int owner_unavailable = 93;
constexpr int send_failed = 94;
enum class Stage : std::uint32_t { attempted, checked, done, deny, allow };
struct Frame { Stage stage; std::uint64_t issue; std::uint64_t writer; };
struct Request { std::uint64_t issue, controller, executor; };
enum class Case { normal, revoke, retry, after_check, after_done, missing, wrong_issue, wrong_pid, lost_reply };

void initialize(const fs::path& root) {
    for (const auto* name : {"client", "external"}) {
        check(fs::create_directories(root / name));
        persist(root / name / "journal.log", O_CREAT | O_EXCL, "W38\n");
    }
    persist(root / "external" / "owner.lock", O_CREAT | O_EXCL, "");
}

bool available(const fs::path& root) {
    const int fd = ::open((root / "external" / "owner.lock").c_str(), O_RDWR);
    check(fd >= 0);
    const int rc = ::flock(fd, LOCK_EX | LOCK_NB);
    const int error = errno;
    check(::close(fd) == 0);
    check(rc == 0 || (rc == -1 && error == EWOULDBLOCK));
    return rc == 0;
}

fs::path record(const fs::path& root, std::uint64_t issue, const char* kind) {
    return root / ("revoke-" + std::to_string(issue) + "-" + kind + ".log");
}

std::string request_line(const Request& req) {
    return fields(req.issue, req.controller, req.executor) + "\n";
}
std::string confirmation(const Request& req, std::uint64_t witness) {
    return fields(req.issue, req.executor, witness) + "\n";
}

// A separate process, started before the executor. Never inherits its lock.
// The ACK certifies recording the revoke, not that the executor has stopped.
void witness(const fs::path& root, int fd, Case scenario) {
    const auto request = read_value<Request>(fd);
    if (!request) return;
    const auto& req = *request;
    check(req.controller == static_cast<std::uint64_t>(::getppid()));
    check(!available(root));
    check(bytes(record(root, req.issue, "request")) == request_line(req));
    for (const auto* name : {"client", "external"}) {
        const auto entries = read_journal(root / name);
        check(!entries.empty() && entries.back().issue == req.issue &&
              entries.back().writer == req.executor &&
              entries.back().phase == (scenario == Case::after_done ? Phase::done : Phase::attempted));
    }
    if (scenario == Case::missing) throw UnavailableJournal{};
    auto ack = req;
    if (scenario == Case::wrong_issue) ++ack.issue;
    const auto writer = scenario == Case::wrong_pid ? req.controller : std::uint64_t(::getpid());
    persist(record(root, req.issue, "ack"), O_CREAT | O_EXCL, confirmation(ack, writer));
}

bool revoked(const fs::path& root, const Request& req, std::uint64_t witness_pid) {
    const auto ask = record(root, req.issue, "request");
    const auto ack = record(root, req.issue, "ack");
    if (!fs::exists(ask) && !fs::exists(ack)) return false;
    if (!fs::exists(ask) || !fs::exists(ack)) throw UnavailableJournal{};
    if (bytes(ask) != request_line(req) || bytes(ack) != confirmation(req, witness_pid))
        throw InvalidRevoke{};
    return true;
}

void execute(const fs::path& root, int fd, std::uint64_t issue, std::uint64_t witness_pid) {
    const Request req{issue, std::uint64_t(::getppid()), std::uint64_t(::getpid())};
    const auto report = [&](Stage stage) { write_value(fd, Frame{stage, issue, req.executor}); };
    const auto barrier = [&](Stage stage) {
        report(stage);
        const auto next = read_value<Message>(fd);
        check(next && next->type == Type::execute && next->issue == issue &&
              next->sender == req.controller);
    };
    const auto append = [&](Phase phase) {
        append_journal(root / "client", issue, phase);
        append_journal(root / "external", issue, phase);
    };
    std::optional<LocalLock> lock;
    try {
        lock.emplace(root / "external");
    } catch (const std::runtime_error&) {
        _exit(owner_unavailable);
    }
    const auto local = read_journal(root / "client");
    const auto external = read_journal(root / "external");
    if (latest_phase(local, issue) || latest_phase(external, issue)) {
        report(Stage::deny);
        return;
    }
    append(Phase::attempted);
    barrier(Stage::attempted);
    if (revoked(root, req, witness_pid)) {
        report(Stage::deny);
        return;
    }
    // Deliberately expose the gap between the last check and the effect.
    barrier(Stage::checked);
    write_effect(root / "external", issue, req.controller);
    append(Phase::done);
    barrier(Stage::done);
    try {
        report(Stage::allow);
    } catch (const std::runtime_error&) {
        _exit(send_failed);
    }
    append(Phase::acked);
}

struct Child {
    Process process;
    int fd = -1;
    std::uint64_t pid() const { return static_cast<std::uint64_t>(process.pid); }
    void finish(int code) {
        check(::close(fd) == 0);
        fd = -1;
        echeck(exited_with(process.wait(), code));
    }
};

template<class Work>
Child spawn(Work work) {
    int pair[2];
    check(::socketpair(AF_UNIX, SOCK_STREAM, 0, pair) == 0);
    const auto pid = ::fork();
    check(pid >= 0);
    if (!pid) {
        ::close(pair[0]);
        try {
            work(pair[1]);
            _exit(0);
        } catch (const UnavailableJournal&) {
            _exit(external_unavailable);
        } catch (const InvalidRevoke&) {
            _exit(external_invalid);
        } catch (...) {
            _exit(unexpected_failure);
        }
    }
    ::close(pair[1]);
    Child child;
    child.process.pid = pid;
    child.fd = pair[0];
    return child;
}

void exercise(const fs::path& root, std::uint64_t issue, Case scenario) {
    // Capture the immutable prefix before either child can append to it.
    auto history = bytes(root / "client" / "journal.log");
    echeck(history == bytes(root / "external" / "journal.log"));
    echeck(available(root));
    auto owner = spawn([&](int fd) { witness(root, fd, scenario); });
    const auto observer = owner.pid();
    auto worker = spawn([&](int fd) {
        ::close(owner.fd);
        execute(root, fd, issue, observer);
    });
    const Request req{issue, std::uint64_t(::getpid()), worker.pid()};
    echeck(req.controller != req.executor && observer != req.controller && observer != req.executor);
    const auto stage = [&](Stage expected) {
        const auto msg = read_value<Frame>(worker.fd);
        echeck(msg && msg->stage == expected && msg->issue == issue && msg->writer == req.executor);
    };
    const auto advance = [&]() {
        write_value(worker.fd, Message{Type::execute, issue, req.controller});
    };
    const auto ask = record(root, issue, "request");
    const auto ack = record(root, issue, "ack");
    const auto request_revoke = [&]() {
        // A revoker using the executor's own lock cannot commit at this point.
        echeck(!available(root) && !fs::exists(ask) && !fs::exists(ack));
        persist(ask, O_CREAT | O_EXCL, request_line(req));
        echeck(bytes(ask) == request_line(req) && !fs::exists(ack));
        write_value(owner.fd, req);
        const bool missing = scenario == Case::missing;
        owner.finish(missing ? external_unavailable : 0);
        auto expected = req;
        if (scenario == Case::wrong_issue) ++expected.issue;
        const auto pid = scenario == Case::wrong_pid ? req.controller : observer;
        echeck(missing ? !fs::exists(ack) : bytes(ack) == confirmation(expected, pid));
        echeck(!available(root));
    };
    const auto append = [&](Phase phase) {
        history += fields(issue, static_cast<unsigned>(phase), req.executor) + "\n";
    };
    bool effect = false;
    const auto inspect = [&]() {
        for (const auto* name : {"client", "external"})
            echeck(bytes(root / name / "journal.log") == history);
        const auto actions = read_effects(root / "external");
        echeck(actions.size() == (effect ? 1u : 0u));
        if (effect) {
            const auto& action = actions.front();
            echeck(action.issue == issue && action.writer == req.executor && action.requester == req.controller);
            const auto name = "effect-" + std::to_string(issue) + "-" + std::to_string(req.executor) + ".log";
            echeck(bytes(root / "external" / "effects" / name) ==
                   fields(issue, req.controller, req.executor) + "\n");
        }
    };
    if (scenario == Case::retry) {
        stage(Stage::deny);
    } else {
        stage(Stage::attempted);
        append(Phase::attempted);
        inspect();
        if (scenario == Case::revoke || scenario == Case::missing ||
            scenario == Case::wrong_issue || scenario == Case::wrong_pid) {
            request_revoke();
            inspect();
            advance();
            if (scenario == Case::revoke) stage(Stage::deny);
            else echeck(!read_value<Frame>(worker.fd));
        } else {
            advance();
            stage(Stage::checked);
            if (scenario == Case::after_check) request_revoke();
            inspect();
            advance();
            stage(Stage::done);
            effect = true;
            append(Phase::done);
            inspect();
            if (scenario == Case::after_done) request_revoke();
            if (scenario == Case::lost_reply) check(::shutdown(worker.fd, SHUT_RD) == 0);
            advance();
            if (scenario != Case::lost_reply) {
                stage(Stage::allow);
                append(Phase::acked);
            }
        }
    }
    int status = 0;
    if (scenario == Case::missing) status = external_unavailable;
    if (scenario == Case::wrong_issue || scenario == Case::wrong_pid) status = external_invalid;
    if (scenario == Case::lost_reply) status = send_failed;
    worker.finish(status);
    if (owner.fd >= 0) owner.finish(0);
    echeck(available(root));
    inspect();
    std::cout << root.filename().string() << " issue=" << issue << " exit=" << status
              << " effects=" << effect << '\n';
}
} // namespace

int main(int argc, char** argv) {
    if (argc != 2) return 2;
    ::signal(SIGPIPE, SIG_IGN);
    alarm(30);
    const auto root = fs::path(argv[1]) /
        ("snapshot-revoke-" + std::to_string(std::chrono::steady_clock::now().time_since_epoch().count()) +
         "-" + std::to_string(::getpid()));
    check(fs::create_directories(root));
    const auto run = [&](const char* name, Case scenario) {
        initialize(root / name);
        exercise(root / name, 7, scenario);
    };
    run("baseline", Case::normal);
    run("revoke", Case::revoke);
    const auto revoked = root / "revoke";
    const auto request = bytes(record(revoked, 7, "request"));
    const auto ack = bytes(record(revoked, 7, "ack"));
    const auto prefix = bytes(revoked / "external" / "journal.log");
    exercise(revoked, 7, Case::retry);
    echeck(bytes(revoked / "external" / "journal.log") == prefix);
    exercise(revoked, 8, Case::normal);
    echeck(bytes(record(revoked, 7, "request")) == request && bytes(record(revoked, 7, "ack")) == ack);
    echeck(bytes(revoked / "external" / "journal.log").compare(0, prefix.size(), prefix) == 0);
    run("after-check", Case::after_check);
    run("after-done", Case::after_done);
    run("missing", Case::missing);
    run("wrong-issue", Case::wrong_issue);
    run("wrong-pid", Case::wrong_pid);
    run("lost-reply", Case::lost_reply);
    std::cout << "PASS " << checks << " snapshot/revoke checks, CPU only, no live admission\n";
}
