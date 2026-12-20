// SPDX-License-Identifier: MIT
// Show why a valid rolled-back prefix needs an independent consume history.
#include "snapshot_fixture.hpp"

namespace {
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
