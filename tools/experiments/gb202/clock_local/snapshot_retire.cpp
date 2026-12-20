// SPDX-License-Identifier: MIT
// Test durable explicit revocation across owner retirement and client rollback.
#include "snapshot_fixture.hpp"
#include <set>

namespace {

constexpr std::uint32_t revoked_state = 4;
enum class ControlType : std::uint32_t { revoke = 1, delivered = 2, inspect = 3, finish = 4, execute = 5, release = 6 };
enum class Knowledge : std::uint32_t { unknown = 1, delivered = 2, observed = 3 };
enum class BarrierType : std::uint32_t { persisted = 1, delivered = 2, recovered = 3 };
struct ControlMessage { ControlType type; std::uint64_t issue; std::uint64_t sender; };
struct ControllerReport { Knowledge knowledge; std::uint64_t issue; std::uint64_t sender; std::uint64_t writer; };
struct Barrier { BarrierType type; std::uint64_t issue; std::uint64_t sender; std::uint64_t evidence; };
struct InvalidRetirement {};
constexpr int unexpected_error = 90;
struct RetireRecord { std::uint64_t issue; std::uint64_t writer; };
struct OldGroup {
    Process owner;
    Process controller;
    int barrier = -1;
    int controller_channel = -1;
};
struct Successor {
    Process owner;
    int client = -1;
    int barrier = -1;
};

template <typename T>
T read_required(int fd) {
    const auto value = read_value<T>(fd);
    check(value.has_value());
    return *value;
}

// W44 models one explicit revocation. A header or a partial record is insufficient.
RetireRecord read_retirement(const fs::path& root) {
    std::ifstream input(root / "owner-journal.log", std::ios::binary);
    if (!input.is_open()) throw UnavailableJournal{};
    const auto validate = [](bool ok) {
        if (!ok) throw InvalidRetirement{};
    };
    std::string header, line;
    validate(std::getline(input, header) && header == "W44");
    validate(std::getline(input, line) && !input.eof());
    validate(input.peek() == std::char_traits<char>::eof() && !input.bad());
    std::istringstream row(line);
    RetireRecord record{};
    std::uint32_t state;
    validate(bool(row >> record.issue >> state >> record.writer));
    validate(record.issue && state == revoked_state && record.writer &&
          line == fields(record.issue, revoked_state, record.writer));
    return record;
}

void write_barrier(int fd, BarrierType type, std::uint64_t issue, std::uint64_t evidence) {
    write_value(fd, Barrier{type, issue, static_cast<std::uint64_t>(::getpid()), evidence});
}

void old_owner_main(const fs::path& root, std::uint64_t issue, int control, int barrier) {
    const auto self = static_cast<std::uint64_t>(::getpid());
    persist(root / "owner-journal.log", O_CREAT | O_EXCL, "W44\n");
    const auto request = read_required<ControlMessage>(control);
    check(request.type == ControlType::revoke && request.issue == issue && request.sender > 0);
    persist(root / "owner-journal.log", O_APPEND, fields(issue, revoked_state, self) + "\n");
    write_barrier(barrier, BarrierType::persisted, issue, request.sender);
    // Both paths stop at the same barrier. The harness either kills or releases us.
    const auto release = read_required<ControlMessage>(barrier);
    check(release.type == ControlType::release && release.issue == issue &&
          release.sender == static_cast<std::uint64_t>(::getppid()));
    write_value(control, Message{Type::deny, issue, self});
    const auto ack = read_required<ControlMessage>(control);
    check(ack.type == ControlType::delivered && ack.issue == issue && ack.sender == request.sender);
    write_barrier(barrier, BarrierType::delivered, issue, request.sender);
    (void)read_value<ControlMessage>(barrier);
    check(false);
}

void controller_main(const fs::path& root, std::uint64_t issue, pid_t owner, int owner_fd, int reports) {
    const auto self = static_cast<std::uint64_t>(::getpid());
    const auto harness = static_cast<std::uint64_t>(::getppid());
    write_value(owner_fd, ControlMessage{ControlType::revoke, issue, self});
    const auto response = read_value<Message>(owner_fd);
    if (response) {
        check(response->type == Type::deny && response->issue == issue &&
              response->sender == static_cast<std::uint64_t>(owner));
        write_value(owner_fd, ControlMessage{ControlType::delivered, issue, self});
        write_value(reports, ControllerReport{Knowledge::delivered, issue, self,
                                              static_cast<std::uint64_t>(owner)});
    } else {
        write_value(reports, ControllerReport{Knowledge::unknown, issue, self, 0});
    }

    const auto inspect = read_required<ControlMessage>(reports);
    check(inspect.type == ControlType::inspect && inspect.issue == issue && inspect.sender == harness);
    const auto record = read_retirement(root);
    if (record.issue != issue || record.writer != static_cast<std::uint64_t>(owner))
        throw InvalidRetirement{};
    write_value(reports, ControllerReport{Knowledge::observed, issue, self, record.writer});
    const auto finish = read_required<ControlMessage>(reports);
    check(finish.type == ControlType::finish && finish.issue == issue && finish.sender == harness);
}

OldGroup spawn_old_group(const fs::path& root, std::uint64_t issue) {
    int control[2];
    int barrier[2];
    int reports[2];
    check(::socketpair(AF_UNIX, SOCK_STREAM, 0, control) == 0);
    check(::socketpair(AF_UNIX, SOCK_STREAM, 0, barrier) == 0);
    check(::socketpair(AF_UNIX, SOCK_STREAM, 0, reports) == 0);
    OldGroup group;
    const pid_t owner = ::fork();
    check(owner >= 0);
    if (owner == 0) {
        ::close(control[0]);
        ::close(barrier[0]);
        ::close(reports[0]);
        ::close(reports[1]);
        try {
            old_owner_main(root, issue, control[1], barrier[1]);
            _exit(0);
        } catch (...) {
            _exit(unexpected_error);
        }
    }
    group.owner.pid = owner;
    ::close(control[1]);
    ::close(barrier[1]);

    const pid_t controller = ::fork();
    check(controller >= 0);
    if (controller == 0) {
        ::close(barrier[0]);
        ::close(reports[0]);
        try {
            controller_main(root, issue, owner, control[0], reports[1]);
            _exit(0);
        } catch (const UnavailableJournal&) {
            _exit(external_unavailable);
        } catch (const InvalidRetirement&) {
            _exit(external_invalid);
        } catch (...) {
            _exit(unexpected_error);
        }
    }
    group.controller.pid = controller;
    ::close(control[0]);
    ::close(reports[1]);
    group.barrier = barrier[0];
    group.controller_channel = reports[0];
    return group;
}

// Only the journal tells the successor which issued permit was revoked.
using Issued = std::set<std::uint64_t>;

void successor_main(const fs::path& root, Issued available, int client, int barrier) {
    const auto self = static_cast<std::uint64_t>(::getpid());
    const auto requester = static_cast<std::uint64_t>(::getppid());
    const auto record = read_retirement(root);
    if (!available.erase(record.issue)) throw InvalidRetirement{};
    write_barrier(barrier, BarrierType::recovered, record.issue, record.writer);

    for (;;) {
        const auto request = read_required<ControlMessage>(client);
        check(request.sender == requester);
        if (request.type == ControlType::finish) {
            check(request.issue == 0);
            return;
        }
        check(request.type == ControlType::execute && request.issue > 0);
        const auto issue = request.issue;
        if (!available.erase(issue)) {
            write_value(client, Message{Type::deny, issue, self});
            continue;
        }
        write_effect(root, issue, requester);
        const auto effects = read_effects(root);
        check(effects.size() == 1 && effects[0].issue == issue &&
              effects[0].requester == requester && effects[0].writer == self);
        const auto name = "effect-" + std::to_string(issue) + "-" + std::to_string(self) + ".log";
        check(bytes(root / "effects" / name) == fields(issue, requester, self) + "\n");
        write_value(client, Message{Type::allow, issue, self});
    }
}

Successor spawn_successor(const fs::path& root, const Issued& issued) {
    int client[2];
    int barrier[2];
    check(::socketpair(AF_UNIX, SOCK_STREAM, 0, client) == 0);
    check(::socketpair(AF_UNIX, SOCK_STREAM, 0, barrier) == 0);
    Successor successor;
    const pid_t owner = ::fork();
    check(owner >= 0);
    if (owner == 0) {
        ::close(client[0]);
        ::close(barrier[0]);
        try {
            successor_main(root, issued, client[1], barrier[1]);
            _exit(0);
        } catch (const UnavailableJournal&) {
            _exit(external_unavailable);
        } catch (const InvalidRetirement&) {
            _exit(external_invalid);
        } catch (...) {
            _exit(unexpected_error);
        }
    }
    successor.owner.pid = owner;
    ::close(client[1]);
    ::close(barrier[1]);
    successor.client = client[0];
    successor.barrier = barrier[0];
    return successor;
}

void expect_barrier(int fd, BarrierType type, std::uint64_t issue, pid_t sender, std::uint64_t evidence) {
    const auto barrier = read_required<Barrier>(fd);
    echeck(barrier.type == type && barrier.issue == issue &&
           barrier.sender == static_cast<std::uint64_t>(sender) && barrier.evidence == evidence);
}

void expect_report(OldGroup& group, Knowledge knowledge, std::uint64_t issue,
                   pid_t sender, std::uint64_t writer) {
    const auto report = read_required<ControllerReport>(group.controller_channel);
    echeck(report.knowledge == knowledge && report.issue == issue &&
           report.sender == static_cast<std::uint64_t>(sender) && report.writer == writer);
}

void send_control(int fd, ControlType type, std::uint64_t issue) {
    write_value(fd, ControlMessage{type, issue, static_cast<std::uint64_t>(::getpid())});
}

void expect_response(int fd, Type type, std::uint64_t issue, pid_t owner) {
    const auto response = read_required<Message>(fd);
    echeck(response.type == type && response.issue == issue &&
           response.sender == static_cast<std::uint64_t>(owner));
}

std::uint64_t restored_issue(const fs::path& path) {
    const auto raw = bytes(path);
    std::istringstream input(raw);
    std::uint64_t issue{}, sender{};
    std::uint32_t type{};
    check(bool(input >> issue >> type >> sender));
    check(issue && type == static_cast<std::uint32_t>(Type::allow) &&
          sender == static_cast<std::uint64_t>(::getpid()) && raw == fields(issue, type, sender) + "\n");
    return issue;
}

enum class Change { none, missing, truncated, header_only };

void run_scenario(const fs::path& dir, bool deliver, std::uint64_t retired,
                  std::uint64_t fresh, bool fresh_first, Change change = Change::none) {
    const auto root = dir / "external";
    const auto journal = root / "owner-journal.log";
    const auto client = dir / "client" / "permit";
    const auto snapshot = dir / "saved-permit";
    const auto harness = static_cast<std::uint64_t>(::getpid());
    const auto permitted = fields(retired, static_cast<std::uint32_t>(Type::allow), harness) + "\n";
    check(fs::create_directories(root) && fs::create_directories(client.parent_path()));
    persist(client, O_CREAT | O_EXCL, permitted);
    echeck(fs::copy_file(client, snapshot) && bytes(snapshot) == permitted);
    // The test harness changes the client state, independently of controller knowledge.
    persist(client, O_TRUNC, "no permit\n");
    echeck(bytes(client) == "no permit\n");

    auto old = spawn_old_group(root, retired);
    const pid_t writer = old.owner.pid;
    const pid_t controller = old.controller.pid;
    const auto saved = "W44\n" + fields(retired, revoked_state, writer) + "\n";
    expect_barrier(old.barrier, BarrierType::persisted, retired, writer, controller);
    echeck(bytes(journal) == saved && read_effects(root).empty());
    if (deliver) {
        send_control(old.barrier, ControlType::release, retired);
        expect_barrier(old.barrier, BarrierType::delivered, retired, writer, controller);
        expect_report(old, Knowledge::delivered, retired, controller, writer);
    }
    echeck(writer > 0 && ::kill(writer, SIGKILL) == 0);
    const auto status = old.owner.wait();
    echeck(WIFSIGNALED(status) && WTERMSIG(status) == SIGKILL);
    echeck(!read_value<Barrier>(old.barrier));
    check(::close(old.barrier) == 0);
    if (!deliver) expect_report(old, Knowledge::unknown, retired, controller, 0);
    echeck(bytes(journal) == saved && read_effects(root).empty());

    echeck(fs::copy_file(snapshot, client, fs::copy_options::overwrite_existing));
    echeck(bytes(client) == permitted && restored_issue(client) == retired);
    // Only the harness injects faults. Both readers must independently reject them.
    if (change == Change::missing) echeck(fs::remove(journal));
    if (change == Change::truncated) fs::resize_file(journal, saved.size() - 1);
    if (change == Change::header_only) fs::resize_file(journal, 4);
    const bool intact = change == Change::none;
    const int code = intact ? 0 : (change == Change::missing ? external_unavailable : external_invalid);
    const auto verify_journal = [&] {
        if (change == Change::missing) echeck(!fs::exists(journal));
        else if (change == Change::truncated) echeck(bytes(journal) == saved.substr(0, saved.size() - 1));
        else if (change == Change::header_only) echeck(bytes(journal) == "W44\n");
        else echeck(bytes(journal) == saved);
    };
    send_control(old.controller_channel, ControlType::inspect, retired);
    if (intact) {
        expect_report(old, Knowledge::observed, retired, controller, writer);
        send_control(old.controller_channel, ControlType::finish, retired);
    }
    echeck(!read_value<ControllerReport>(old.controller_channel));
    echeck(exited_with(old.controller.wait(), code));
    check(::close(old.controller_channel) == 0);
    verify_journal();

    auto successor = spawn_successor(root, {retired, fresh});
    const pid_t owner = successor.owner.pid;
    echeck(owner > 0 && owner != writer && owner != controller);
    bool acted = false;
    const auto inspect = [&] {
        verify_journal();
        const auto effects = read_effects(root);
        echeck(effects.size() == (acted ? 1u : 0u));
        if (acted) {
            const auto name = "effect-" + std::to_string(fresh) + "-" + std::to_string(owner) + ".log";
            echeck(bytes(root / "effects" / name) == fields(fresh, harness, owner) + "\n");
        }
    };
    if (intact) {
        expect_barrier(successor.barrier, BarrierType::recovered, retired, owner, writer);
        inspect();
        const auto attempt = [&](std::uint64_t id, Type expected) {
            send_control(successor.client, ControlType::execute, id);
            expect_response(successor.client, expected, id, owner);
            if (expected == Type::allow) acted = true;
            inspect();
        };
        if (fresh_first) attempt(fresh, Type::allow);
        attempt(restored_issue(client), Type::deny);
        if (!fresh_first) attempt(fresh, Type::allow);
        attempt(fresh, Type::deny);
        attempt(restored_issue(client), Type::deny);
        attempt(999, Type::deny);  // never issued
        send_control(successor.client, ControlType::finish, 0);
    }
    echeck(!read_value<Barrier>(successor.barrier));
    echeck(!read_value<Message>(successor.client));
    echeck(exited_with(successor.owner.wait(), code));
    check(::close(successor.client) == 0 && ::close(successor.barrier) == 0);
    inspect();
    std::cout << dir.filename().string() << " before=" << (deliver ? "delivered" : "unknown")
              << " observed=" << intact << " exit=" << code << " effects=" << acted << '\n';
}
} // namespace

int main(int argc, char** argv) try {
    if (argc != 2) return 2;
    ::signal(SIGPIPE, SIG_IGN);
    alarm(30);
    const auto root = fs::path(argv[1]) /
        ("snapshot-retire-" + std::to_string(std::chrono::steady_clock::now().time_since_epoch().count()) +
         "-" + std::to_string(::getpid()));
    check(fs::create_directories(root));
    run_scenario(root / "undelivered", false, 7, 8, false);
    run_scenario(root / "delivered", true, 7, 8, false);
    run_scenario(root / "fresh-first", false, 81, 19, true);
    run_scenario(root / "missing", false, 7, 8, false, Change::missing);
    run_scenario(root / "truncated", true, 7, 8, false, Change::truncated);
    run_scenario(root / "header-only", false, 7, 8, false, Change::header_only);
    std::cout << "PASS " << checks << " snapshot/retire checks, CPU only, no live admission\n";
} catch (const std::exception& e) {
    std::cerr << e.what() << '\n';
    return 1;
}
