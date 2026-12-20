// SPDX-License-Identifier: MIT
// Test a device-side generation fence against a stopped stale owner.
#include "snapshot_fixture.hpp"
#include <set>
#include <sys/prctl.h>

namespace {

constexpr int unexpected_error = 90;
enum class ReplyKind : std::uint32_t { allowed = 1, denied = 2, revoked = 3, current = 4, attempted = 5 };
enum class CommandKind : std::uint32_t { revoke = 1, inspect = 2, finish = 3 };
enum class Order { action_first, revoke_first };
struct Action { std::uint64_t issue, generation, sender; };
struct Command { CommandKind type; std::uint64_t generation, sender; };
struct Reply { ReplyKind type; std::uint64_t issue, generation, writer; };
struct Event { std::uint64_t generation, writer; };
struct Device {
    Process process;
    int action = -1;
    int control = -1;
    int inspect = -1;
    int events = -1;
};
struct Guest {
    Process process;
    int stages = -1;
};

template <typename T>
T read_required(int fd) {
    const auto value = read_value<T>(fd);
    check(value.has_value());
    return *value;
}

void guard_child(pid_t parent) {
    check(::prctl(PR_SET_PDEATHSIG, SIGKILL) == 0 && ::getppid() == parent);
}

bool send_reply(int fd, const Reply& reply) {
    const auto* data = reinterpret_cast<const char*>(&reply);
    for (std::size_t sent = 0; sent < sizeof reply;) {
        const auto n = ::send(fd, data + sent, sizeof reply - sent, MSG_NOSIGNAL);
        if (n < 0 && errno == EINTR) continue;
        if (n < 0 && (errno == EPIPE || errno == ECONNRESET)) return false;
        check(n > 0);
        sent += static_cast<std::size_t>(n);
    }
    return true;
}

void close_fd(int& fd) {
    if (fd < 0) return;
    check(::close(fd) == 0);
    fd = -1;
}

void device_main(const fs::path& root, int action, int control, int inspect, int events, Order order) {
    const auto self = static_cast<std::uint64_t>(::getpid());
    std::uint64_t generation = 1;
    std::set<std::uint64_t> consumed;
    const auto handle_action = [&] {
        if (action < 0) return;
        const auto request = read_value<Action>(action);
        if (!request) {
            close_fd(action);
            return;
        }
        check(request->issue > 0 && request->sender > 0 && request->generation > 0);
        const bool valid = request->generation == generation && !consumed.count(request->issue);
        if (valid) {
            write_effect(root, request->issue, request->sender);
            consumed.insert(request->issue);
        }
        send_reply(action, Reply{valid ? ReplyKind::allowed : ReplyKind::denied,
                                 request->issue, generation, self});
    };
    const auto handle_control = [&](int& fd) {
        if (fd < 0) return false;
        const auto command = read_value<Command>(fd);
        if (!command) {
            close_fd(fd);
            return false;
        }
        check(command->sender > 0);
        if (command->type == CommandKind::finish) return true;
        if (command->type == CommandKind::revoke) {
            check(command->generation > generation);
            generation = command->generation;
            write_value(events, Event{generation, self});
            send_reply(fd, Reply{ReplyKind::revoked, 0, generation, self});
            return false;
        }
        check(command->type == CommandKind::inspect);
        send_reply(fd, Reply{ReplyKind::current, 0, generation, self});
        return false;
    };
    for (;;) {
        pollfd fds[] = {{action, POLLIN, 0}, {control, POLLIN, 0}, {inspect, POLLIN, 0}};
        int ready;
        do { ready = ::poll(fds, 3, -1); } while (ready < 0 && errno == EINTR);
        check(ready > 0);
        if (order == Order::revoke_first && fds[1].revents && handle_control(control)) return;
        if (fds[0].revents) handle_action();
        if (order == Order::action_first && fds[1].revents && handle_control(control)) return;
        if (fds[2].revents && handle_control(inspect)) return;
    }
}

Device spawn_device(const fs::path& root, Order order = Order::action_first) {
    int action[2], control[2], inspect[2], events[2];
    check(::socketpair(AF_UNIX, SOCK_STREAM, 0, action) == 0);
    check(::socketpair(AF_UNIX, SOCK_STREAM, 0, control) == 0);
    check(::socketpair(AF_UNIX, SOCK_STREAM, 0, inspect) == 0);
    check(::socketpair(AF_UNIX, SOCK_STREAM, 0, events) == 0);
    const auto parent = ::getpid();
    const auto pid = ::fork();
    check(pid >= 0);
    if (pid == 0) {
        for (auto* pair : {action, control, inspect, events}) ::close(pair[0]);
        try {
            guard_child(parent);
            device_main(root, action[1], control[1], inspect[1], events[1], order);
            _exit(0);
        } catch (...) {
            _exit(unexpected_error);
        }
    }
    for (auto* pair : {action, control, inspect, events}) ::close(pair[1]);
    Device device;
    device.process.pid = pid;
    device.action = action[0];
    device.control = control[0];
    device.inspect = inspect[0];
    device.events = events[0];
    return device;
}

void finish_device(Device& device) {
    write_value(device.inspect, Command{CommandKind::finish, 0, static_cast<std::uint64_t>(::getpid())});
    close_fd(device.action);
    close_fd(device.control);
    close_fd(device.inspect);
    close_fd(device.events);
    echeck(exited_with(device.process.wait(), 0));
}

void expect_event(Device& device, std::uint64_t generation) {
    const auto event = read_required<Event>(device.events);
    echeck(event.generation == generation && event.writer == static_cast<std::uint64_t>(device.process.pid));
}

void expect_reply(int fd, ReplyKind type, std::uint64_t issue, std::uint64_t generation, pid_t writer) {
    const auto reply = read_required<Reply>(fd);
    echeck(reply.type == type && reply.issue == issue && reply.generation == generation &&
           reply.writer == static_cast<std::uint64_t>(writer));
}

std::uint64_t inspect_device(Device& device) {
    write_value(device.inspect, Command{CommandKind::inspect, 0, static_cast<std::uint64_t>(::getpid())});
    const auto reply = read_required<Reply>(device.inspect);
    echeck(reply.type == ReplyKind::current && reply.issue == 0 &&
           reply.writer == static_cast<std::uint64_t>(device.process.pid));
    return reply.generation;
}

Process spawn_revoker(Device& device, std::uint64_t generation) {
    const auto parent = ::getpid();
    Process observer;
    const auto pid = ::fork();
    check(pid >= 0);
    if (pid == 0) {
        close_fd(device.action);
        close_fd(device.inspect);
        close_fd(device.events);
        try {
            guard_child(parent);
            // The device can persist the revoke, but no response can return here.
            check(::shutdown(device.control, SHUT_RD) == 0);
            write_value(device.control, Command{CommandKind::revoke, generation,
                                                static_cast<std::uint64_t>(parent)});
            check(::raise(SIGSTOP) == 0);
            _exit(unexpected_error);
        } catch (...) {
            _exit(unexpected_error);
        }
    }
    observer.pid = pid;
    return observer;
}

void expect_stopped(pid_t pid) {
    int status = 0;
    pid_t waited;
    do { waited = ::waitpid(pid, &status, WUNTRACED); } while (waited < 0 && errno == EINTR);
    echeck(waited == pid && WIFSTOPPED(status) && WSTOPSIG(status) == SIGSTOP);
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

void initialize_guest(const fs::path& root) {
    check(fs::create_directories(root));
    persist(root / "owner.lock", O_CREAT | O_EXCL, "");
    persist(root / "attempts.log", O_CREAT | O_EXCL, "W53\n");
}

void expect_one_effect(const fs::path& root, std::uint64_t issue, pid_t writer) {
    const auto effects = read_effects(root);
    echeck(effects.size() == 1 && effects[0].issue == issue &&
           effects[0].requester == static_cast<std::uint64_t>(::getpid()) &&
           effects[0].writer == static_cast<std::uint64_t>(writer));
    const auto name = "effect-" + std::to_string(issue) + "-" + std::to_string(writer) + ".log";
    echeck(bytes(root / "effects" / name) ==
           fields(issue, static_cast<std::uint64_t>(::getpid()), writer) + "\n");
}

void guest_main(const fs::path& root, int action, int stages, pid_t device,
                std::uint64_t issue, std::uint64_t generation) {
    LocalLock lock(root);
    const auto self = static_cast<std::uint64_t>(::getpid());
    persist(root / "attempts.log", O_APPEND, fields(issue, generation, self) + "\n");
    write_value(stages, Reply{ReplyKind::attempted, issue, generation, self});
    check(::raise(SIGSTOP) == 0);
    write_value(action, Action{issue, generation, static_cast<std::uint64_t>(::getppid())});
    const auto reply = read_required<Reply>(action);
    check(reply.issue == issue && reply.writer == static_cast<std::uint64_t>(device) &&
          (reply.type == ReplyKind::allowed || reply.type == ReplyKind::denied));
    write_value(stages, Reply{reply.type, issue, reply.generation, self});
}

Guest spawn_guest(const fs::path& root, Device& device, std::uint64_t issue, std::uint64_t generation) {
    int stages[2];
    check(::socketpair(AF_UNIX, SOCK_STREAM, 0, stages) == 0);
    const auto parent = ::getpid();
    const auto pid = ::fork();
    check(pid >= 0);
    if (pid == 0) {
        ::close(stages[0]);
        close_fd(device.control);
        close_fd(device.inspect);
        close_fd(device.events);
        try {
            guard_child(parent);
            guest_main(root, device.action, stages[1], device.process.pid, issue, generation);
            _exit(0);
        } catch (...) {
            _exit(unexpected_error);
        }
    }
    ::close(stages[1]);
    Guest guest;
    guest.process.pid = pid;
    guest.stages = stages[0];
    return guest;
}

void expect_stage(Guest& guest, ReplyKind type, std::uint64_t issue, std::uint64_t generation) {
    const auto stage = read_required<Reply>(guest.stages);
    echeck(stage.type == type && stage.issue == issue && stage.generation == generation &&
           stage.writer == static_cast<std::uint64_t>(guest.process.pid));
}

void finish_guest(Guest& guest, ReplyKind type, std::uint64_t issue, std::uint64_t generation) {
    echeck(::kill(guest.process.pid, SIGCONT) == 0);
    expect_stage(guest, type, issue, generation);
    echeck(exited_with(guest.process.wait(), 0));
    close_fd(guest.stages);
}

void run_guest(const fs::path& root, Device& device, std::uint64_t issue,
               std::uint64_t generation, ReplyKind expected, std::uint64_t current) {
    auto guest = spawn_guest(root, device, issue, generation);
    expect_stage(guest, ReplyKind::attempted, issue, generation);
    expect_stopped(guest.process.pid);
    echeck(!lock_available(root));
    finish_guest(guest, expected, issue, current);
    echeck(lock_available(root));
}

void run_raw(const fs::path& dir) {
    const auto guest_root = dir / "guest";
    const auto device_root = dir / "device";
    initialize_guest(guest_root);
    check(fs::create_directories(device_root));
    persist(dir / "node-generation.log", O_CREAT | O_EXCL, "1\n");
    int stages[2];
    check(::socketpair(AF_UNIX, SOCK_STREAM, 0, stages) == 0);
    const auto parent = ::getpid();
    Guest raw;
    const auto pid = ::fork();
    check(pid >= 0);
    if (pid == 0) {
        ::close(stages[0]);
        try {
            guard_child(parent);
            LocalLock lock(guest_root);
            check(bytes(dir / "node-generation.log") == "1\n");
            persist(guest_root / "attempts.log", O_APPEND, fields(7, 1, ::getpid()) + "\n");
            write_value(stages[1], Reply{ReplyKind::attempted, 7, 1, static_cast<std::uint64_t>(::getpid())});
            check(::raise(SIGSTOP) == 0);
            write_effect(device_root, 7, static_cast<std::uint64_t>(parent));
            write_value(stages[1], Reply{ReplyKind::allowed, 7, 1, static_cast<std::uint64_t>(::getpid())});
            _exit(0);
        } catch (...) {
            _exit(unexpected_error);
        }
    }
    raw.process.pid = pid;
    raw.stages = stages[0];
    ::close(stages[1]);
    expect_stage(raw, ReplyKind::attempted, 7, 1);
    expect_stopped(pid);
    echeck(!lock_available(guest_root));
    persist(dir / "node-generation.log", O_TRUNC, "2\n");
    finish_guest(raw, ReplyKind::allowed, 7, 1);
    echeck(lock_available(guest_root));
    expect_one_effect(device_root, 7, pid);
    echeck(bytes(dir / "node-generation.log") == "2\n");
    std::cout << dir.filename().string() << " counterexample=stale-action-without-device-fence\n";
}

void run_fence(const fs::path& dir) {
    const auto guest_root = dir / "guest";
    const auto device_root = dir / "device";
    initialize_guest(guest_root);
    check(fs::create_directories(device_root));
    auto device = spawn_device(device_root);
    const auto device_pid = device.process.pid;
    auto old = spawn_guest(guest_root, device, 7, 1);
    expect_stage(old, ReplyKind::attempted, 7, 1);
    expect_stopped(old.process.pid);
    echeck(!lock_available(guest_root) && read_effects(device_root).empty());

    auto observer = spawn_revoker(device, 2);
    expect_stopped(observer.pid);
    expect_event(device, 2);
    echeck(::kill(observer.pid, SIGKILL) == 0);
    const auto status = observer.wait();
    echeck(WIFSIGNALED(status) && WTERMSIG(status) == SIGKILL);
    close_fd(device.control);
    finish_guest(old, ReplyKind::denied, 7, 2);
    echeck(lock_available(guest_root) && read_effects(device_root).empty());

    // Use the last confirmed value on purpose. Rejection also reports the new
    // generation. Independent read-back is caller policy, not a device check.
    run_guest(guest_root, device, 8, 1, ReplyKind::denied, 2);
    echeck(read_effects(device_root).empty());
    const auto fresh = inspect_device(device);
    echeck(fresh == 2);
    run_guest(guest_root, device, 8, fresh, ReplyKind::allowed, 2);
    expect_one_effect(device_root, 8, device_pid);
    run_guest(guest_root, device, 8, fresh, ReplyKind::denied, 2);
    expect_one_effect(device_root, 8, device_pid);
    finish_device(device);
    std::cout << dir.filename().string() << " stale=denied fresh=once generation=2\n";
}

void run_queue(const fs::path& dir, Order order) {
    const auto device_root = dir / "device";
    check(fs::create_directories(device_root));
    auto device = spawn_device(device_root, order);
    const auto device_pid = device.process.pid;
    echeck(::kill(device_pid, SIGSTOP) == 0);
    expect_stopped(device_pid);
    write_value(device.action, Action{7, 1, static_cast<std::uint64_t>(::getpid())});
    write_value(device.control, Command{CommandKind::revoke, 2, static_cast<std::uint64_t>(::getpid())});
    echeck(::kill(device_pid, SIGCONT) == 0);
    if (order == Order::action_first) {
        expect_reply(device.action, ReplyKind::allowed, 7, 1, device_pid);
        expect_event(device, 2);
        expect_reply(device.control, ReplyKind::revoked, 0, 2, device_pid);
        expect_one_effect(device_root, 7, device_pid);
    } else {
        expect_event(device, 2);
        expect_reply(device.control, ReplyKind::revoked, 0, 2, device_pid);
        expect_reply(device.action, ReplyKind::denied, 7, 2, device_pid);
        echeck(read_effects(device_root).empty());
    }
    finish_device(device);
    std::cout << dir.filename().string() << " queue-order="
              << (order == Order::action_first ? "action-first" : "revoke-first") << '\n';
}
} // namespace

int main(int argc, char** argv) try {
    if (argc != 2) return 2;
    ::signal(SIGPIPE, SIG_IGN);
    alarm(60);
    const auto root = fs::path(argv[1]) /
        ("snapshot-fence-" + std::to_string(std::chrono::steady_clock::now().time_since_epoch().count()) +
         "-" + std::to_string(::getpid()));
    check(fs::create_directories(root));
    run_raw(root / "raw-counterexample");
    run_fence(root / "device-fence");
    run_queue(root / "queued-action-first", Order::action_first);
    run_queue(root / "queued-revoke-first", Order::revoke_first);
    std::cout << "PASS " << checks << " snapshot/fence checks, real stopped processes, CPU only\n";
} catch (const std::exception& e) {
    std::cerr << e.what() << '\n';
    return 1;
}
