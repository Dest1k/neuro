// SPDX-License-Identifier: MIT
// Two finite local processes: a client and an external witness over IPC.
#include "clock_trial.hpp"
#include <csignal>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <optional>
#include <poll.h>
#include <sstream>
#include <stdexcept>
#include <string>
#include <thread>
#include <sys/wait.h>
#include <fcntl.h>
#include <unistd.h>

namespace {
namespace fs = std::filesystem;
using clock_local::Context;
using clock_local::Frame;
using clock_local::Ms;
using clock_local::Trial;

enum class Phase { closed = 0, issued = 1, consumed = 2, done = 3, acked = 4 };
enum class Type : std::uint32_t { issue = 1, consume = 2, frame = 3, admit = 4, complete = 5, allow = 6, deny = 7 };
enum class Scenario { success, drop_ack, drop_request, revoke, loss };
struct InvalidJournal : std::runtime_error { using std::runtime_error::runtime_error; };
struct ProtocolError : std::runtime_error { using std::runtime_error::runtime_error; };
struct Message {
    Type type;
    Context id;
    Ms now;
    Ms seq;
    int duty;
    int trim;
};
struct Witness {
    Context expected;
    std::uint64_t latest = 0;
    Ms issued_at = 0;
    Ms current_time = 100000;
    Phase phase = Phase::closed;
    bool healthy = true;
    int effects = 0;
    int issue_requests = 0;
    int consume_requests = 0;
    int denied_consume = 0;
    int denied_phase_only = 0;
};
struct Child {
    pid_t pid = -1;
    int in = -1, out = -1, rc = -1;
    ~Child() {
        if (in >= 0) ::close(in);
        if (out >= 0) ::close(out);
        if (pid > 0) {
            int status;
            while (::waitpid(pid, &status, 0) < 0 && errno == EINTR) {}
        }
    }
};

void check(bool condition) {
    if (!condition) throw std::runtime_error("IPC fixture failure");
}
bool domain(const Context& a, const Context& b) {
    return a.boot == b.boot && a.time_namespace == b.time_namespace && a.session == b.session &&
           a.generation == b.generation && a.continuity == b.continuity && a.plan == b.plan;
}
void send_message(int fd, const Message& message) {
    const auto* data = reinterpret_cast<const char*>(&message);
    std::size_t done = 0;
    while (done < sizeof message) {
        const auto n = ::write(fd, data + done, sizeof message - done);
        if (n < 0 && errno == EINTR) continue;
        check(n > 0);
        done += static_cast<std::size_t>(n);
    }
}
std::optional<Message> receive_message(int fd, int timeout_ms) {
    pollfd input{fd, POLLIN, 0};
    int ready;
    do { ready = ::poll(&input, 1, timeout_ms); } while (ready < 0 && errno == EINTR);
    if (ready == 0) return std::nullopt;
    check(ready == 1);
    Message message;
    auto* data = reinterpret_cast<char*>(&message);
    std::size_t done = 0;
    while (done < sizeof message) {
        const auto n = ::read(fd, data + done, sizeof message - done);
        if (n < 0 && errno == EINTR) continue;
        if (n == 0) return std::nullopt;
        check(n > 0);
        done += static_cast<std::size_t>(n);
    }
    return message;
}
void save_journal(const fs::path& path, const Context& id, Ms issued_at, Phase phase) {
    const auto temp = path.string() + ".next";
    {
        std::ofstream out(temp, std::ios::trunc);
        out << id.boot << ' ' << id.time_namespace << ' ' << id.session << ' ' << id.generation << ' '
            << id.continuity << ' ' << id.plan << ' ' << id.issue << ' ' << issued_at << ' '
            << static_cast<int>(phase) << '\n';
        out.flush();
        if (!out) throw std::runtime_error("journal write");
    }
    const int fd = ::open(temp.c_str(), O_RDONLY);
    check(fd >= 0 && ::fsync(fd) == 0);
    ::close(fd);
    fs::rename(temp, path);
}

enum class Reply { allow, deny };
class Client {
    fs::path journal;
    int input, output;
    std::optional<Trial> trial;
    Context active{};
    Ms issued_at = 0;
    Phase restored = Phase::closed;
    Reply request(Type type, const Context& id, Ms now) {
        send_message(output, Message{type, id, now, 0, 0, 0});
        const auto reply = receive_message(input, 200);
        if (!reply) throw ProtocolError("missing witness reply");
        if (reply->type == Type::deny && reply->id.same(id)) return Reply::deny;
        if (reply->type == Type::allow && reply->id.same(id)) return Reply::allow;
        throw ProtocolError("wrong witness reply");
    }
    Frame frame() {
        const auto message = receive_message(input, 200);
        if (!message || message->type != Type::frame) throw ProtocolError("missing frame");
        return Frame{message->id, message->now, message->seq, message->duty, message->trim};
    }

public:
    Client(fs::path path, int in, int out) : journal(std::move(path)), input(in), output(out) {
        if (!fs::exists(journal)) return;
        std::ifstream input_file(journal);
        int phase = 0;
        std::string extra;
        if (!(input_file >> active.boot >> active.time_namespace >> active.session >> active.generation >>
              active.continuity >> active.plan >> active.issue >> issued_at >> phase) ||
            (input_file >> extra) || !active.boot || !active.time_namespace || !active.session ||
            !active.generation || !active.continuity || !active.plan || !active.issue || issued_at <= 0 ||
            phase < static_cast<int>(Phase::issued) || phase > static_cast<int>(Phase::acked))
            throw InvalidJournal("invalid client journal");
        restored = static_cast<Phase>(phase);
    }
    bool issue(const Context& id, Ms now) {
        if (request(Type::issue, id, now) != Reply::allow) return false;
        active = id;
        issued_at = now;
        restored = Phase::issued;
        trial.emplace(id, now);
        save_journal(journal, id, issued_at, Phase::issued);
        return true;
    }
    bool resume(const Context& id, Ms now) {
        if (restored != Phase::issued || !active.same(id) || now < issued_at ||
            request(Type::consume, id, now) != Reply::allow) return false;
        trial.emplace(id, issued_at);
        if (!trial->consume(id, now, true)) return false;
        save_journal(journal, id, issued_at, Phase::consumed);
        restored = Phase::consumed;
        return true;
    }
    bool consume(const Context& id, Ms now) {
        if (!trial || !active.same(id) || request(Type::consume, id, now) != Reply::allow) return false;
        if (!trial->consume(id, now, true)) return false;
        save_journal(journal, id, issued_at, Phase::consumed);
        return true;
    }
    bool receive(const Context& id, Ms now) {
        if (!trial || !active.same(id)) return false;
        return trial->receive(frame(), now);
    }
    bool admit(const Context& id, Ms now) {
        if (!trial || !active.same(id) || !trial->admit(id, now, true, true)) return false;
        if (request(Type::admit, id, now) != Reply::allow) return false;
        save_journal(journal, id, issued_at, Phase::done);
        return true;
    }
    bool complete(const Context& id, Ms now) {
        if (!trial || !active.same(id) || !trial->admit(id, now, true, true) ||
            request(Type::complete, id, now) != Reply::allow) return false;
        save_journal(journal, id, issued_at, Phase::acked);
        return true;
    }
};

bool client_main(const fs::path& journal, const Context& id, int input, int output, bool resume, Ms now) {
    Client client(journal, input, output);
    if (resume) {
        if (!client.resume(id, now)) return false;
    } else if (!client.issue(id, now) || !client.consume(id, now)) return false;
    if (!client.receive(id, now) || !client.receive(id, now)) return false;
    if (!client.admit(id, now)) return false;
    return client.complete(id, now);
}

void respond(int fd, const Message& request, bool allow) {
    send_message(fd, Message{allow ? Type::allow : Type::deny, request.id, request.now, 0, 0, 0});
}
void publish(int fd, const Context& id, Ms now, Ms seq, int duty, int trim) {
    send_message(fd, Message{Type::frame, id, now, seq, duty, trim});
}

void witness_main(Witness& witness, Scenario scenario, int input, int output) {
    for (;;) {
        const auto request = receive_message(input, 2000);
        if (!request) return;
        switch (request->type) {
            case Type::issue: {
                ++witness.issue_requests;
                const bool allow = witness.healthy && domain(witness.expected, request->id) &&
                    request->id.issue > witness.latest &&
                    (witness.phase == Phase::closed || witness.phase == Phase::acked);
                if (allow) {
                    witness.latest = request->id.issue;
                    witness.issued_at = witness.current_time;
                    witness.phase = Phase::issued;
                }
                respond(output, *request, allow);
                break;
            }
            case Type::consume: {
                ++witness.consume_requests;
                const bool eligible = witness.healthy && domain(witness.expected, request->id) &&
                    request->id.issue == witness.latest &&
                    witness.current_time >= witness.issued_at &&
                    witness.current_time - witness.issued_at < 15000;
                if (scenario == Scenario::drop_request) continue;
                const bool allow = eligible && witness.phase == Phase::issued;
                if (eligible && !allow) ++witness.denied_phase_only;
                if (allow) witness.phase = Phase::consumed;
                else ++witness.denied_consume;
                if (scenario == Scenario::loss) witness.healthy = false;
                if (scenario == Scenario::drop_ack || scenario == Scenario::loss) continue;
                respond(output, *request, allow);
                if (allow) {
                    publish(output, request->id, witness.current_time, 1, 0, 1);
                    publish(output, request->id, witness.current_time, 2, 1000, 0);
                }
                break;
            }
            case Type::admit: {
                const bool allow = witness.healthy && domain(witness.expected, request->id) &&
                    request->id.issue == witness.latest && witness.phase == Phase::consumed;
                if (allow) {
                    witness.phase = Phase::done;
                    ++witness.effects;
                }
                respond(output, *request, allow);
                if (allow && scenario == Scenario::revoke) witness.phase = Phase::closed;
                break;
            }
            case Type::complete: {
                const bool allow = witness.healthy && domain(witness.expected, request->id) &&
                    request->id.issue == witness.latest && witness.phase == Phase::done;
                if (allow) witness.phase = Phase::acked;
                respond(output, *request, allow);
                break;
            }
            default: respond(output, *request, false);
        }
    }
}

Child launch(const fs::path& journal, const Context& id, Witness& witness, Scenario scenario,
             bool resume = false, Ms now = 100000, Ms observer_now = 0) {
    int to_child[2], to_witness[2];
    check(::pipe(to_child) == 0 && ::pipe(to_witness) == 0);
    const pid_t pid = ::fork();
    check(pid >= 0);
    if (!pid) {
        ::close(to_child[1]);
        ::close(to_witness[0]);
        int rc = 1;
        try { rc = client_main(journal, id, to_child[0], to_witness[1], resume, now) ? 0 : 2; }
        catch (const InvalidJournal&) { rc = 3; }
        catch (...) { rc = 4; }
        ::close(to_witness[1]);
        ::close(to_child[0]);
        _exit(rc);
    }
    ::close(to_child[0]);
    ::close(to_witness[1]);
    witness.current_time = observer_now ? observer_now : now;
    try {
        witness_main(witness, scenario, to_witness[0], to_child[1]);
    } catch (...) {
        ::close(to_witness[0]);
        ::close(to_child[1]);
        ::kill(pid, SIGKILL);
        int status = 0;
        while (::waitpid(pid, &status, 0) < 0 && errno == EINTR) {}
        throw;
    }
    ::close(to_witness[0]);
    ::close(to_child[1]);
    int status = 0;
    pid_t done = 0;
    for (int attempt = 0; attempt < 2000 && done == 0; ++attempt) {
        done = ::waitpid(pid, &status, WNOHANG);
        if (done < 0 && errno == EINTR) { done = 0; continue; }
        if (done == 0) std::this_thread::sleep_for(std::chrono::milliseconds(1));
    }
    if (done == 0) {
        ::kill(pid, SIGKILL);
        do { done = ::waitpid(pid, &status, 0); } while (done < 0 && errno == EINTR);
    }
    check(done == pid && WIFEXITED(status));
    return Child{-1, -1, -1, WEXITSTATUS(status)};
}

int checks = 0;
void echeck(bool value) {
    ++checks;
    if (!value) throw std::runtime_error("case " + std::to_string(checks));
}
Context identity(std::uint64_t issue) { return Context{1, 2, 3, 4, 5, 6, issue}; }

void boundary(const fs::path& root) {
    fs::create_directories(root);
    for (const bool allow : {true, false}) {
        const auto journal = root / (allow ? "boundary-14999.journal" : "boundary-15000.journal");
        Witness external{identity(7)};
        {
            const auto child = launch(journal, identity(7), external, Scenario::drop_request);
            echeck(child.rc == 4);
            echeck(external.phase == Phase::issued && external.effects == 0);
        }
        const auto before = external;
        {
            const auto early = launch(journal, identity(7), external, Scenario::success, true,
                                      before.issued_at - 1);
            echeck(early.rc == 2 && external.consume_requests == before.consume_requests &&
                   external.phase == Phase::issued && external.effects == 0);
        }
        const auto now = before.issued_at + (allow ? 14999 : 15000);
        {
            const auto child = launch(journal, identity(7), external, Scenario::success, true, now);
            echeck(child.rc == (allow ? 0 : 2));
            echeck(external.issue_requests == before.issue_requests);
            echeck(external.consume_requests == before.consume_requests + 1);
            if (allow) {
                echeck(external.phase == Phase::acked && external.effects == 1);
            } else {
                echeck(external.phase == Phase::issued && external.effects == 0);
                echeck(external.denied_consume == before.denied_consume + 1);
                echeck(external.denied_phase_only == before.denied_phase_only);
            }
        }
    }
}

void scenario(const fs::path& root) {
    const auto journal = root / "client.journal";
    Witness external{identity(7)};
    {
        const auto child = launch(journal, identity(7), external, Scenario::drop_ack);
        echeck(child.rc == 4);
        echeck(external.phase == Phase::consumed && external.effects == 0);
    }
    const auto copy = root / "restart.journal";
    fs::copy_file(journal, copy);
    const auto before_restart = external;
    {
        const auto child = launch(copy, identity(7), external, Scenario::success, true);
        echeck(child.rc == 2);
        echeck(external.issue_requests == before_restart.issue_requests);
        echeck(external.consume_requests == before_restart.consume_requests + 1);
        echeck(external.denied_consume == before_restart.denied_consume + 1);
        echeck(external.denied_phase_only == before_restart.denied_phase_only + 1);
        echeck(external.phase == Phase::consumed && external.effects == 0);
    }
    {
        const auto child = launch(copy, identity(8), external, Scenario::success);
        echeck(child.rc == 2);
        echeck(external.phase == Phase::consumed && external.effects == 0);
    }
    const auto before_mismatch = external;
    {
        const auto child = launch(copy, identity(8), external, Scenario::success, true);
        echeck(child.rc == 2);
        echeck(external.issue_requests == before_mismatch.issue_requests &&
               external.consume_requests == before_mismatch.consume_requests &&
               external.effects == before_mismatch.effects);
    }
    external.phase = Phase::closed;
    {
        const auto child = launch(copy, identity(8), external, Scenario::success);
        echeck(child.rc == 0);
        echeck(external.phase == Phase::acked && external.latest == 8 && external.effects == 1);
    }
    {
        const auto child = launch(copy, identity(8), external, Scenario::success);
        echeck(child.rc == 2);
        echeck(external.effects == 1 && external.phase == Phase::acked);
    }
    {
        const auto child = launch(copy, identity(9), external, Scenario::revoke);
        echeck(child.rc == 2);
        echeck(external.phase == Phase::closed && external.effects == 2 && external.latest == 9);
    }
    {
        const auto child = launch(copy, identity(10), external, Scenario::success);
        echeck(child.rc == 0);
        echeck(external.phase == Phase::acked && external.effects == 3);
    }
    {
        const auto child = launch(copy, identity(11), external, Scenario::loss);
        echeck(child.rc == 4);
    }
    const auto before = external.effects;
    {
        const auto child = launch(copy, identity(12), external, Scenario::success);
        echeck(child.rc == 2);
        echeck(!external.healthy && external.effects == before && external.latest == 11);
    }
    const auto bad = root / "bad.journal";
    { std::ofstream out(bad, std::ios::trunc); out << "corrupt\n"; }
    const auto before_bad = external;
    {
        const auto child = launch(bad, identity(7), external, Scenario::success, true);
        echeck(child.rc == 3);
        echeck(external.issue_requests == before_bad.issue_requests &&
               external.consume_requests == before_bad.consume_requests &&
               external.effects == before_bad.effects);
    }
    std::cout << "PASS " << checks << " IPC checks, no live admission\n";
}
} // namespace

int main(int argc, char** argv) {
    if (argc != 2) return 2;
    alarm(15);
    const auto root = fs::path(argv[1]) /
        ("witness-ipc-" + std::to_string(std::chrono::steady_clock::now().time_since_epoch().count()) +
         "-" + std::to_string(::getpid()));
    fs::create_directories(root);
    boundary(root / "boundaries");
    scenario(root);
    return 0;
}
