// SPDX-License-Identifier: MIT
// Test durable permit consumption across owner restart and client/VM rollback.
#include "snapshot_fixture.hpp"
#include <set>
#include <sys/prctl.h>

namespace {

constexpr std::uint32_t revoked_state = 4;
constexpr int unexpected_error = 90;
constexpr int response_lost = 94;
struct InvalidContinuity {};
enum class StageType : std::uint32_t { attempted = 1, denied = 2, done = 3, response_sent = 4, resume = 5 };
struct Stage { StageType type; std::uint64_t issue; std::uint64_t writer; };
enum class Plan { complete, kill_after_attempt, lose_response, kill_after_response };
struct Owner {
    Process process;
    int client = -1;
    int control = -1;
};

template <typename T>
T read_required(int fd) {
    const auto value = read_value<T>(fd);
    check(value.has_value());
    return *value;
}

std::vector<JournalEntry> read_consumption(const fs::path& root) {
    std::ifstream input(root / "journal.log");
    if (!input.is_open()) throw UnavailableJournal{};
    const auto validate = [](bool ok) {
        if (!ok) throw InvalidContinuity{};
    };
    std::vector<JournalEntry> entries;
    std::map<std::uint64_t, JournalEntry> previous;
    std::string line;
    validate(std::getline(input, line) && !input.eof() && line == "W52");
    while (std::getline(input, line)) {
        validate(!input.eof());
        std::istringstream row(line);
        std::uint64_t issue = 0, writer = 0;
        std::uint32_t phase = 0;
        validate(bool(row >> issue >> phase >> writer));
        validate(issue > 0 && writer > 0 && phase >= 1 && phase <= 3 &&
                 line == fields(issue, phase, writer));
        const auto prior = previous.find(issue);
        if (prior == previous.end()) {
            validate(phase == static_cast<std::uint32_t>(Phase::attempted));
        } else {
            validate(prior->second.writer == writer &&
                     phase == static_cast<std::uint32_t>(prior->second.phase) + 1);
        }
        entries.push_back(JournalEntry{issue, static_cast<Phase>(phase), writer});
        previous[issue] = entries.back();
    }
    validate(input.eof() && !input.bad());
    return entries;
}

std::set<std::uint64_t> read_revocations(const fs::path& root) {
    std::ifstream input(root / "revocations.log");
    if (!input.is_open()) throw UnavailableJournal{};
    const auto validate = [](bool ok) {
        if (!ok) throw InvalidContinuity{};
    };
    std::set<std::uint64_t> revoked;
    std::string line;
    validate(std::getline(input, line) && !input.eof() && line == "W52R");
    while (std::getline(input, line)) {
        validate(!input.eof());
        std::istringstream row(line);
        std::uint64_t issue = 0, writer = 0;
        std::uint32_t state = 0;
        validate(bool(row >> issue >> state >> writer));
        validate(issue > 0 && writer > 0 && state == revoked_state &&
                 line == fields(issue, state, writer));
        validate(revoked.insert(issue).second);
    }
    validate(input.eof() && !input.bad());
    return revoked;
}

void append_consumption(const fs::path& root, std::uint64_t issue, Phase phase) {
    persist(root / "journal.log", O_APPEND,
            fields(issue, static_cast<std::uint32_t>(phase), ::getpid()) + "\n");
}

void write_stage(int fd, StageType type, std::uint64_t issue) {
    write_value(fd, Stage{type, issue, static_cast<std::uint64_t>(::getpid())});
}

void owner_main(const fs::path& root, int client, int control) {
    LocalLock lock(root);
    const auto self = static_cast<std::uint64_t>(::getpid());
    const auto requester = static_cast<std::uint64_t>(::getppid());
    const auto request = read_required<Message>(client);
    check(request.type == Type::execute && request.issue > 0 && request.sender == requester);
    const auto issue = request.issue;
    const auto revoked = read_revocations(root);
    const auto consumed = read_consumption(root);
    if (revoked.count(issue) || latest_phase(consumed, issue)) {
        write_stage(control, StageType::denied, issue);
        write_value(client, Message{Type::deny, issue, self});
        return;
    }

    const auto wait_resume = [&] {
        const auto stage = read_required<Stage>(control);
        check(stage.type == StageType::resume && stage.issue == issue && stage.writer == requester);
    };
    append_consumption(root, issue, Phase::attempted);
    write_stage(control, StageType::attempted, issue);
    wait_resume();
    write_effect(root, issue, requester);
    append_consumption(root, issue, Phase::done);
    write_stage(control, StageType::done, issue);
    wait_resume();
    try {
        write_value(client, Message{Type::allow, issue, self});
    } catch (...) {
        _exit(response_lost);
    }
    write_stage(control, StageType::response_sent, issue);
    wait_resume();
    append_consumption(root, issue, Phase::acked);
}

void guard_child(pid_t parent) {
    check(::prctl(PR_SET_PDEATHSIG, SIGKILL) == 0 && ::getppid() == parent);
}

Owner spawn_owner(const fs::path& root) {
    int client[2];
    int control[2];
    check(::socketpair(AF_UNIX, SOCK_STREAM, 0, client) == 0);
    check(::socketpair(AF_UNIX, SOCK_STREAM, 0, control) == 0);
    const auto parent = ::getpid();
    const auto pid = ::fork();
    check(pid >= 0);
    if (pid == 0) {
        ::close(client[0]);
        ::close(control[0]);
        try {
            guard_child(parent);
            owner_main(root, client[1], control[1]);
            _exit(0);
        } catch (const UnavailableJournal&) {
            _exit(external_unavailable);
        } catch (const InvalidContinuity&) {
            _exit(external_invalid);
        } catch (...) {
            _exit(unexpected_error);
        }
    }
    ::close(client[1]);
    ::close(control[1]);
    Owner owner;
    owner.process.pid = pid;
    owner.client = client[0];
    owner.control = control[0];
    return owner;
}

void close_owner(Owner& owner) {
    check(::close(owner.client) == 0);
    check(::close(owner.control) == 0);
    owner.client = -1;
    owner.control = -1;
}

void expect_stage(Owner& owner, StageType type, std::uint64_t issue) {
    const auto stage = read_required<Stage>(owner.control);
    echeck(stage.type == type && stage.issue == issue &&
           stage.writer == static_cast<std::uint64_t>(owner.process.pid));
}

void resume_owner(Owner& owner, std::uint64_t issue) {
    write_value(owner.control, Stage{StageType::resume, issue, static_cast<std::uint64_t>(::getpid())});
}

Outcome execute(const fs::path& root, std::uint64_t issue, Plan plan = Plan::complete) {
    auto owner = spawn_owner(root);
    Outcome outcome;
    outcome.writer = owner.process.pid;
    write_value(owner.client, Message{Type::execute, issue, static_cast<std::uint64_t>(::getpid())});
    const auto first = read_value<Stage>(owner.control);
    if (!first) {
        outcome.response = read_value<Message>(owner.client);
        outcome.status = owner.process.wait();
        close_owner(owner);
        return outcome;
    }
    echeck(first->issue == issue && first->writer == static_cast<std::uint64_t>(owner.process.pid));
    if (first->type == StageType::denied) {
        outcome.response = read_value<Message>(owner.client);
        outcome.status = owner.process.wait();
        echeck(!read_value<Stage>(owner.control));
        close_owner(owner);
        return outcome;
    }
    echeck(first->type == StageType::attempted);
    if (plan == Plan::kill_after_attempt) {
        echeck(::kill(owner.process.pid, SIGKILL) == 0);
        outcome.status = owner.process.wait();
        outcome.response = read_value<Message>(owner.client);
        echeck(!read_value<Stage>(owner.control));
        close_owner(owner);
        return outcome;
    }

    resume_owner(owner, issue);
    expect_stage(owner, StageType::done, issue);
    if (plan == Plan::lose_response) echeck(::shutdown(owner.client, SHUT_RD) == 0);
    resume_owner(owner, issue);
    if (plan == Plan::lose_response) {
        outcome.response = read_value<Message>(owner.client);
        outcome.status = owner.process.wait();
        echeck(!read_value<Stage>(owner.control));
        close_owner(owner);
        return outcome;
    }

    outcome.response = read_value<Message>(owner.client);
    expect_stage(owner, StageType::response_sent, issue);
    if (plan == Plan::kill_after_response) {
        echeck(::kill(owner.process.pid, SIGKILL) == 0);
        outcome.status = owner.process.wait();
    } else {
        resume_owner(owner, issue);
        outcome.status = owner.process.wait();
    }
    echeck(!read_value<Stage>(owner.control));
    close_owner(owner);
    return outcome;
}

void expect_response(const Outcome& outcome, Type type, std::uint64_t issue) {
    echeck(outcome.response && outcome.response->type == type && outcome.response->issue == issue &&
           outcome.response->sender == static_cast<std::uint64_t>(outcome.writer));
}

bool lock_available(const fs::path& root) {
    const int fd = ::open((root / "owner.lock").c_str(), O_RDWR);
    check(fd >= 0);
    const int rc = ::flock(fd, LOCK_EX | LOCK_NB);
    const int error = errno;
    if (rc == 0) check(::flock(fd, LOCK_UN) == 0);
    check(::close(fd) == 0);
    check(rc == 0 || (rc == -1 && error == EWOULDBLOCK));
    return rc == 0;
}

void revoke_and_stop(const fs::path& root, std::uint64_t issue) {
    int channel[2], response[2];
    check(::socketpair(AF_UNIX, SOCK_STREAM, 0, channel) == 0);
    check(::socketpair(AF_UNIX, SOCK_STREAM, 0, response) == 0);
    const auto parent = ::getpid();
    Process observer;
    const auto pid = ::fork();
    check(pid >= 0);
    if (pid == 0) {
        ::close(channel[0]);
        ::close(response[0]);
        try {
            guard_child(parent);
            LocalLock lock(root);
            persist(root / "revocations.log", O_APPEND,
                    fields(issue, revoked_state, ::getpid()) + "\n");
            // The test barrier is distinct from the controller's reply.
            write_stage(channel[1], StageType::denied, issue);
            (void)read_required<Stage>(channel[1]);
            write_value(response[1], Message{Type::deny, issue, static_cast<std::uint64_t>(::getpid())});
            _exit(unexpected_error);
        } catch (...) {
            _exit(unexpected_error);
        }
    }
    observer.pid = pid;
    ::close(channel[1]);
    ::close(response[1]);
    const auto persisted = read_required<Stage>(channel[0]);
    echeck(persisted.type == StageType::denied && persisted.issue == issue &&
           persisted.writer == static_cast<std::uint64_t>(pid));
    echeck(!lock_available(root));
    echeck(::kill(pid, SIGKILL) == 0);
    const auto status = observer.wait();
    echeck(WIFSIGNALED(status) && WTERMSIG(status) == SIGKILL);
    echeck(!read_value<Stage>(channel[0]));
    echeck(!read_value<Message>(response[0]));
    check(::close(response[0]) == 0);
    check(::close(channel[0]) == 0);
    echeck(lock_available(root));
}

fs::path client_permit(const fs::path& root) {
    return root / "client" / "permit";
}

void initialize(const fs::path& root) {
    check(fs::create_directories(root / "external"));
    check(fs::create_directories(root / "client"));
    persist(root / "external" / "journal.log", O_CREAT | O_EXCL, "W52\n");
    persist(root / "external" / "revocations.log", O_CREAT | O_EXCL, "W52R\n");
    persist(root / "external" / "owner.lock", O_CREAT | O_EXCL, "");
    const auto permit = fields(7, static_cast<std::uint32_t>(Type::allow), ::getpid()) + "\n";
    persist(client_permit(root), O_CREAT | O_EXCL, permit);
}

std::uint64_t read_client(const fs::path& root) {
    const auto raw = bytes(client_permit(root));
    std::istringstream input(raw);
    std::uint64_t issue = 0;
    echeck(bool(input >> issue) && issue > 0 &&
           raw == fields(issue, static_cast<std::uint32_t>(Type::allow), ::getpid()) + "\n");
    return issue;
}

void restore_client(const fs::path& root, const fs::path& saved) {
    echeck(bytes(saved) != bytes(client_permit(root)));
    echeck(fs::copy_file(saved, client_permit(root), fs::copy_options::overwrite_existing));
    echeck(bytes(saved) == bytes(client_permit(root)));
}

void expect_effect(const fs::path& root, std::uint64_t issue, pid_t writer) {
    // Full bytes include the requester, issue and expected writer.
    // The caller checks the total count since several effects may coexist.
    const auto name = "effect-" + std::to_string(issue) + "-" + std::to_string(writer) + ".log";
    echeck(bytes(root / "effects" / name) ==
           fields(issue, static_cast<std::uint64_t>(::getpid()), writer) + "\n");
}

void run_restart(const fs::path& dir, Plan plan) {
    const auto root = dir / "vm";
    const auto external = root / "external";
    initialize(root);
    echeck(fs::copy_file(client_permit(root), dir / "saved-permit"));
    revoke_and_stop(external, 7);
    const auto revocations = bytes(external / "revocations.log");
    persist(client_permit(root), O_TRUNC,
            fields(8, static_cast<std::uint32_t>(Type::allow), ::getpid()) + "\n");
    const auto fresh = read_client(root);
    echeck(fresh == 8);
    const auto first = execute(external, fresh, plan);
    std::size_t initial_effects = 0;
    Phase expected_phase = Phase::attempted;
    if (plan == Plan::kill_after_attempt) {
        echeck(WIFSIGNALED(first.status) && WTERMSIG(first.status) == SIGKILL && !first.response);
    } else if (plan == Plan::lose_response) {
        echeck(exited_with(first.status, response_lost) && !first.response);
        expected_phase = Phase::done;
        initial_effects = 1;
    } else if (plan == Plan::kill_after_response) {
        echeck(WIFSIGNALED(first.status) && WTERMSIG(first.status) == SIGKILL);
        expect_response(first, Type::allow, 8);
        expected_phase = Phase::done;
        initial_effects = 1;
    } else {
        echeck(exited_with(first.status, 0));
        expect_response(first, Type::allow, 8);
        expected_phase = Phase::acked;
        initial_effects = 1;
    }
    auto entries = read_consumption(external);
    echeck(latest_phase(entries, 8) == expected_phase);
    echeck(read_effects(external).size() == initial_effects);
    if (initial_effects) expect_effect(external, 8, first.writer);
    restore_client(root, dir / "saved-permit");
    const auto consumption = bytes(external / "journal.log");

    const auto restored = read_client(root);
    echeck(restored == 7);
    for (const auto issue : {restored, fresh, fresh}) {
        const auto retry = execute(external, issue);
        expect_response(retry, Type::deny, issue);
        echeck(exited_with(retry.status, 0));
        echeck(bytes(external / "journal.log") == consumption);
        echeck(bytes(external / "revocations.log") == revocations);
        echeck(read_effects(external).size() == initial_effects);
    }

    const auto independent = execute(external, 9);
    expect_response(independent, Type::allow, 9);
    echeck(exited_with(independent.status, 0));
    entries = read_consumption(external);
    echeck(latest_phase(entries, 8) == expected_phase && latest_phase(entries, 9) == Phase::acked);
    echeck(read_effects(external).size() == initial_effects + 1);
    expect_effect(external, 9, independent.writer);
    const auto final_consumption = bytes(external / "journal.log");
    const auto repeated_independent = execute(external, 9);
    expect_response(repeated_independent, Type::deny, 9);
    echeck(exited_with(repeated_independent.status, 0));
    echeck(bytes(external / "journal.log") == final_consumption);
    echeck(bytes(external / "revocations.log") == revocations);
    echeck(read_effects(external).size() == initial_effects + 1);
    expect_effect(external, 9, independent.writer);
    if (initial_effects) expect_effect(external, 8, first.writer);
    std::cout << dir.filename().string() << " restart=denied fresh_phase="
              << static_cast<unsigned>(expected_phase) << " effects=" << initial_effects + 1 << '\n';
}

enum class Change { consumption_missing, consumption_invalid, revocation_missing, revocation_invalid };

void run_fault(const fs::path& dir, Change change) {
    const auto root = dir / "vm";
    const auto external = root / "external";
    initialize(root);
    revoke_and_stop(external, 7);
    const auto first = execute(external, 8);
    expect_response(first, Type::allow, 8);
    echeck(exited_with(first.status, 0));
    expect_effect(external, 8, first.writer);
    const auto revocations = bytes(external / "revocations.log");
    const bool consumption = change == Change::consumption_missing || change == Change::consumption_invalid;
    const bool missing = change == Change::consumption_missing || change == Change::revocation_missing;
    const auto path = external / (consumption ? "journal.log" : "revocations.log");
    if (missing) echeck(fs::remove(path));
    else persist(path, O_APPEND, consumption ? "9 1 12345" : "9 4 12345");
    const auto damaged = missing ? std::string() : bytes(path);
    for (const auto issue : {8, 9}) {
        const auto retry = execute(external, issue);
        echeck(!retry.response && exited_with(retry.status, missing ? external_unavailable : external_invalid));
        expect_effect(external, 8, first.writer);
        echeck(missing ? !fs::exists(path) : bytes(path) == damaged);
    }
    if (consumption) echeck(bytes(external / "revocations.log") == revocations);
    std::cout << dir.filename().string() << " exit=" << (missing ? external_unavailable : external_invalid)
              << " effects=1\n";
}

void copy_tree(const fs::path& source, const fs::path& destination) {
    check(fs::create_directory(destination));
    for (const auto& entry : fs::directory_iterator(source))
        fs::copy(entry.path(), destination / entry.path().filename(), fs::copy_options::recursive);
}

void restore_tree(const fs::path& snapshot, const fs::path& root) {
    fs::remove_all(root);
    copy_tree(snapshot, root);
}

void run_vm_rollback(const fs::path& dir, bool revoked) {
    const auto root = dir / "vm";
    const auto snapshot = dir / "golden";
    initialize(root);
    copy_tree(root, snapshot);
    if (revoked) {
        revoke_and_stop(root / "external", 7);
        echeck(read_revocations(root / "external").count(7) == 1);
        restore_tree(snapshot, root);
        echeck(read_revocations(root / "external").empty());
        const auto replay = execute(root / "external", 7);
        expect_response(replay, Type::allow, 7);
        echeck(exited_with(replay.status, 0));
        echeck(read_effects(root / "external").size() == 1);
        expect_effect(root / "external", 7, replay.writer);
        std::cout << dir.filename().string() << " counterexample=revocation-lost\n";
        return;
    }

    const auto before = execute(root / "external", 7);
    expect_response(before, Type::allow, 7);
    echeck(exited_with(before.status, 0));
    echeck(read_effects(root / "external").size() == 1);
    expect_effect(root / "external", 7, before.writer);
    restore_tree(snapshot, root);
    echeck(read_consumption(root / "external").empty());
    const auto after = execute(root / "external", 7);
    expect_response(after, Type::allow, 7);
    echeck(exited_with(after.status, 0) && after.writer != before.writer);
    echeck(read_effects(root / "external").size() == 1);
    expect_effect(root / "external", 7, after.writer);
    echeck(before.writer != after.writer);
    std::cout << dir.filename().string() << " counterexample=2-logical-actions\n";
}
} // namespace

int main(int argc, char** argv) try {
    if (argc != 2) return 2;
    ::signal(SIGPIPE, SIG_IGN);
    alarm(60);
    const auto root = fs::path(argv[1]) /
        ("snapshot-continuity-" + std::to_string(std::chrono::steady_clock::now().time_since_epoch().count()) +
         "-" + std::to_string(::getpid()));
    check(fs::create_directories(root));
    run_restart(root / "after-attempt", Plan::kill_after_attempt);
    run_restart(root / "lost-response", Plan::lose_response);
    run_restart(root / "after-response", Plan::kill_after_response);
    run_restart(root / "after-ack", Plan::complete);
    run_fault(root / "consumption-missing", Change::consumption_missing);
    run_fault(root / "consumption-invalid", Change::consumption_invalid);
    run_fault(root / "revocation-missing", Change::revocation_missing);
    run_fault(root / "revocation-invalid", Change::revocation_invalid);
    run_vm_rollback(root / "vm-rollback-consumed", false);
    run_vm_rollback(root / "vm-rollback-revoked", true);
    std::cout << "PASS " << checks << " snapshot/continuity checks, real processes, CPU only, no live admission\n";
} catch (const std::exception& e) {
    std::cerr << e.what() << '\n';
    return 1;
}
