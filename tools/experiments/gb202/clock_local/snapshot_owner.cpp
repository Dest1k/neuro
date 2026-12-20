// SPDX-License-Identifier: MIT
// Test a single owner serializing action starts and independent revocation.
#include "snapshot_fixture.hpp"
#include <initializer_list>
#include <sys/prctl.h>

namespace {

enum class DecisionType : std::uint32_t { accepted = 1, revoked = 2, done = 3 };
enum class CommandType : std::uint32_t { start = 1, revoke = 2, finish = 3 };
enum class OwnerEventType : std::uint32_t {
    accepted = 1, revoked, completed, late, retry_denied, start_denied, started
};
enum class ClientEventType : std::uint32_t { sent = 1, first_denied = 2, retry_denied = 3 };

struct Intent { std::uint64_t issue; std::uint64_t client; };
struct Command { CommandType type; std::uint64_t issue; std::uint64_t controller; };
struct OwnerEvent { OwnerEventType type; std::uint64_t issue; std::uint64_t owner; std::uint64_t evidence; };
struct ClientEvent { ClientEventType type; std::uint64_t issue; std::uint64_t client; };
struct Scenario {
    Process owner;
    Process client;
    int control = -1;
    int client_events = -1;
};

template <typename T>
T read_required(int fd) {
    const auto value = read_value<T>(fd);
    check(value.has_value());
    return *value;
}

void append_decision(const fs::path& root, std::uint64_t issue, DecisionType type) {
    persist(root / "decisions.log", O_APPEND,
            fields(issue, static_cast<std::uint32_t>(type), ::getpid()) + "\n");
}

std::string expected_decisions(std::uint64_t issue,
                               std::initializer_list<DecisionType> types, pid_t owner) {
    std::string result = "W43\n";
    for (const auto type : types) {
        result += fields(issue, static_cast<std::uint32_t>(type), static_cast<std::uint64_t>(owner)) + "\n";
    }
    return result;
}

void write_owner_event(int fd, OwnerEventType type, std::uint64_t issue, std::uint64_t evidence) {
    write_value(fd, OwnerEvent{type, issue, static_cast<std::uint64_t>(::getpid()), evidence});
}

Command read_command(int fd, std::uint64_t issue, std::uint64_t controller) {
    const auto command = read_required<Command>(fd);
    check(command.issue == issue && command.controller == controller);
    return command;
}

// Check the complete record, including the actual requester and exact encoding.
bool one_effect(const fs::path& root, Intent intent, std::uint64_t owner) {
    const auto records = read_effects(root);
    const auto name = "effect-" + std::to_string(intent.issue) + "-" + std::to_string(owner) + ".log";
    return records.size() == 1 && records[0].issue == intent.issue &&
           records[0].requester == intent.client && records[0].writer == owner &&
           bytes(root / "effects" / name) == fields(intent.issue, intent.client, owner) + "\n";
}

// Losing the client cannot undo revocation or block a later controller command.
bool deny(int fd, std::uint64_t issue, std::uint64_t owner) {
    const Message response{Type::deny, issue, owner};
    const auto* data = reinterpret_cast<const char*>(&response);
    for (std::size_t sent = 0; sent < sizeof response;) {
        const auto n = ::send(fd, data + sent, sizeof response - sent, MSG_NOSIGNAL);
        if (n < 0 && errno == EINTR) continue;
        if (n < 0 && (errno == EPIPE || errno == ECONNRESET)) return false;
        check(n > 0);
        sent += static_cast<std::size_t>(n);
    }
    return true;
}

void owner_main(const fs::path& root, std::uint64_t issue, int control, int client) {
    const auto owner = static_cast<std::uint64_t>(::getpid());
    const auto controller = static_cast<std::uint64_t>(::getppid());
    persist(root / "decisions.log", O_CREAT | O_EXCL, "W43\n");
    const auto intent = read_required<Intent>(client);
    check(intent.issue == issue && intent.client > 0);
    append_decision(root, issue, DecisionType::accepted);
    write_owner_event(control, OwnerEventType::accepted, issue, intent.client);

    auto state = DecisionType::accepted;
    bool connected = true;
    for (;;) {
        // Waiting for a retry must not stall the independent control channel.
        pollfd fds[] = {{control, POLLIN, 0}, {connected ? client : -1, POLLIN, 0}};
        int n;
        do { n = ::poll(fds, 2, -1); } while (n < 0 && errno == EINTR);
        check(n > 0);
        if (!fds[0].revents) {
            const auto retry = read_value<Intent>(client);
            if (!retry) {
                connected = false;
                continue;
            }
            check(state == DecisionType::revoked && retry->issue == issue && retry->client == intent.client);
            connected = deny(client, issue, owner);
            write_owner_event(control, OwnerEventType::retry_denied, issue, intent.client);
            continue;
        }
        const auto cmd = read_command(control, issue, controller);
        if (cmd.type == CommandType::finish) {
            check(state != DecisionType::accepted);
            return;
        }
        if (cmd.type == CommandType::revoke) {
            if (state == DecisionType::done) {
                check(one_effect(root, intent, owner));
                write_owner_event(control, OwnerEventType::late, issue, 1);
                continue;
            }
            if (state == DecisionType::accepted) {
                append_decision(root, issue, DecisionType::revoked);
                state = DecisionType::revoked;
            }
            check(read_effects(root).empty());
            write_owner_event(control, OwnerEventType::revoked, issue, 0);
            if (connected) connected = deny(client, issue, owner);
            continue;
        }
        check(cmd.type == CommandType::start);
        if (state != DecisionType::accepted) {
            write_owner_event(control, OwnerEventType::start_denied, issue, state == DecisionType::done);
            continue;
        }
        // The owner has committed to start. No second command is processed until done.
        write_owner_event(control, OwnerEventType::started, issue, intent.client);
        check(::raise(SIGSTOP) == 0);  // deterministic test barrier before the effect
        write_effect(root, issue, intent.client);
        check(one_effect(root, intent, owner));
        append_decision(root, issue, DecisionType::done);
        state = DecisionType::done;
        write_owner_event(control, OwnerEventType::completed, issue, 1);
    }
}

void client_main(std::uint64_t issue, pid_t owner, int owner_fd, int events) {
    const auto self = static_cast<std::uint64_t>(::getpid());
    const auto expected_owner = static_cast<std::uint64_t>(owner);
    const Intent intent{issue, self};
    write_value(owner_fd, intent);
    write_value(events, ClientEvent{ClientEventType::sent, issue, self});
    check(::raise(SIGSTOP) == 0);
    const auto first = read_required<Message>(owner_fd);
    check(first.type == Type::deny && first.issue == issue && first.sender == expected_owner);
    write_value(events, ClientEvent{ClientEventType::first_denied, issue, self});
    write_value(owner_fd, intent);
    const auto retry = read_required<Message>(owner_fd);
    check(retry.type == Type::deny && retry.issue == issue && retry.sender == expected_owner);
    write_value(events, ClientEvent{ClientEventType::retry_denied, issue, self});
}

Scenario spawn_scenario(const fs::path& root, std::uint64_t issue) {
    int control[2];
    int intent[2];
    int events[2];
    check(::socketpair(AF_UNIX, SOCK_STREAM, 0, control) == 0);
    check(::socketpair(AF_UNIX, SOCK_STREAM, 0, intent) == 0);
    check(::socketpair(AF_UNIX, SOCK_STREAM, 0, events) == 0);

    // A stopped child cannot read EOF if the test controller disappears.
    const auto controller = ::getpid();
    const auto guard_child = [controller]() {
        check(::prctl(PR_SET_PDEATHSIG, SIGKILL) == 0 && ::getppid() == controller);
    };
    Scenario scenario;
    const pid_t owner = ::fork();
    check(owner >= 0);
    if (owner == 0) {
        ::close(control[0]);
        ::close(intent[0]);
        ::close(events[0]);
        ::close(events[1]);
        try {
            guard_child();
            owner_main(root, issue, control[1], intent[1]);
            _exit(0);
        } catch (...) {
            _exit(external_invalid);
        }
    }
    scenario.owner.pid = owner;
    ::close(control[1]);
    ::close(intent[1]);

    const pid_t client = ::fork();
    check(client >= 0);
    if (client == 0) {
        ::close(control[0]);
        ::close(events[0]);
        try {
            guard_child();
            client_main(issue, owner, intent[0], events[1]);
            _exit(0);
        } catch (...) {
            _exit(external_invalid);
        }
    }
    scenario.client.pid = client;
    ::close(intent[0]);
    ::close(events[1]);
    scenario.control = control[0];
    scenario.client_events = events[0];
    return scenario;
}

void send_command(Scenario& scenario, std::uint64_t issue, CommandType type) {
    write_value(scenario.control, Command{type, issue, static_cast<std::uint64_t>(::getpid())});
}

void expect_owner(Scenario& scenario, OwnerEventType type, std::uint64_t issue, std::uint64_t evidence) {
    const auto event = read_required<OwnerEvent>(scenario.control);
    echeck(event.type == type && event.issue == issue &&
           event.owner == static_cast<std::uint64_t>(scenario.owner.pid) && event.evidence == evidence);
}

void expect_client(Scenario& scenario, ClientEventType type, std::uint64_t issue) {
    const auto event = read_required<ClientEvent>(scenario.client_events);
    echeck(event.type == type && event.issue == issue &&
           event.client == static_cast<std::uint64_t>(scenario.client.pid));
}

void close_scenario(Scenario& scenario) {
    ::close(scenario.control);
    ::close(scenario.client_events);
}

void expect_stopped(pid_t pid) {
    int status{};
    pid_t waited;
    do { waited = ::waitpid(pid, &status, WUNTRACED); } while (waited < 0 && errno == EINTR);
    echeck(waited == pid && WIFSTOPPED(status) && WSTOPSIG(status) == SIGSTOP);
}

enum class Order { revoke_live, revoke_gone, start_queued, start_done };

void exercise(const fs::path& root, Order order) {
    constexpr std::uint64_t issue = 7;
    const bool revoked = order == Order::revoke_live || order == Order::revoke_gone;
    echeck(fs::create_directories(root));
    auto scenario = spawn_scenario(root, issue);
    const pid_t owner = scenario.owner.pid;
    const pid_t client = scenario.client.pid;
    echeck(owner > 0 && client > 0 && owner != client && ::getpid() != owner && ::getpid() != client);
    const auto request = [&](CommandType type) { send_command(scenario, issue, type); };
    const auto expect = [&](OwnerEventType type, std::uint64_t evidence) {
        expect_owner(scenario, type, issue, evidence);
    };
    const auto accepted = expected_decisions(issue, {DecisionType::accepted}, owner);
    const auto final = expected_decisions(issue, {DecisionType::accepted,
        revoked ? DecisionType::revoked : DecisionType::done}, owner);
    const auto inspect = [&](bool terminal) {
        echeck(bytes(root / "decisions.log") == (terminal ? final : accepted));
        if (terminal && !revoked)
            echeck(one_effect(root, Intent{issue, std::uint64_t(client)}, owner));
        else
            echeck(read_effects(root).empty());
    };
    expect_client(scenario, ClientEventType::sent, issue);
    expect_stopped(client);
    expect(OwnerEventType::accepted, client);
    inspect(false);
    if (order != Order::revoke_live) {
        echeck(::kill(client, SIGKILL) == 0);
        const auto status = scenario.client.wait();
        echeck(WIFSIGNALED(status) && WTERMSIG(status) == SIGKILL);
    }
    if (revoked) {
        request(CommandType::revoke);
        expect(OwnerEventType::revoked, 0);
        inspect(true);
        // The controller can challenge the decision while the client is still stopped.
        request(CommandType::start);
        expect(OwnerEventType::start_denied, 0);
        inspect(true);
        if (order == Order::revoke_live) {
            echeck(::kill(client, SIGCONT) == 0);
            expect_client(scenario, ClientEventType::first_denied, issue);
            expect(OwnerEventType::retry_denied, client);
            expect_client(scenario, ClientEventType::retry_denied, issue);
            echeck(exited_with(scenario.client.wait(), 0));
            inspect(true);
        }
    } else {
        request(CommandType::start);
        expect(OwnerEventType::started, client);
        expect_stopped(owner);
        inspect(false);
        if (order == Order::start_queued) {
            // The request is in the socket before the effect, but no reply is possible yet.
            request(CommandType::revoke);
            pollfd reply{scenario.control, POLLIN, 0};
            echeck(::poll(&reply, 1, 0) == 0);
            inspect(false);
        }
        echeck(::kill(owner, SIGCONT) == 0);
        expect(OwnerEventType::completed, 1);
        inspect(true);
        if (order == Order::start_done) request(CommandType::revoke);
        expect(OwnerEventType::late, 1);
        inspect(true);
        request(CommandType::start);
        expect(OwnerEventType::start_denied, 1);
        inspect(true);
    }
    request(CommandType::finish);
    echeck(exited_with(scenario.owner.wait(), 0));
    echeck(!read_value<OwnerEvent>(scenario.control));
    echeck(!read_value<ClientEvent>(scenario.client_events));
    close_scenario(scenario);
    inspect(true);
    std::cout << root.filename().string() << (revoked ? " revoked effects=0" : " late effects=1") << '\n';
}
} // namespace

int main(int argc, char** argv) try {
    if (argc != 2) return 2;
    ::signal(SIGPIPE, SIG_IGN);
    alarm(30);
    const auto root = fs::path(argv[1]) /
        ("snapshot-owner-" + std::to_string(std::chrono::steady_clock::now().time_since_epoch().count()) +
         "-" + std::to_string(::getpid()));
    check(fs::create_directories(root));
    exercise(root / "revoke-live", Order::revoke_live);
    exercise(root / "revoke-gone", Order::revoke_gone);
    exercise(root / "start-queued", Order::start_queued);
    exercise(root / "start-done", Order::start_done);
    std::cout << "PASS " << checks << " snapshot/owner checks, CPU only, no live admission\n";
} catch (const std::exception& e) {
    std::cerr << e.what() << '\n';
    return 1;
}
