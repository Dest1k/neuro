// SPDX-License-Identifier: MIT
// Offline LOCAL54 invocation contract. This fixture cannot issue a live grant.
#include "clock_trial.hpp"
#include "snapshot_fixture.hpp"
#include <set>
#include <sys/prctl.h>
#include <sys/syscall.h>
#include <time.h>

namespace {

using clock_local::Context;
using clock_local::Frame;
using clock_local::Ms;
using clock_local::Trial;
constexpr int unexpected_error = 90;
Ms current_boot_ms() {
    timespec ts{};
    check(::clock_gettime(CLOCK_BOOTTIME, &ts) == 0);
    return ts.tv_sec * 1000 + ts.tv_nsec / 1000000;
}
const Ms origin = current_boot_ms();
enum class ReplyKind : std::uint32_t {
    allowed = 1, denied = 2, revoked = 3, current = 4, attempted = 5,
    registered = 6, consumed = 7, retired = 8,
};
enum class RequestKind : std::uint32_t { register_permit = 1, execute = 2, retire = 3 };
enum class CommandKind : std::uint32_t { revoke = 1, inspect = 2, inspect_issue = 3, finish = 4, drop_action_reply = 5 };
enum class EventKind : std::uint32_t { generation = 1, effect = 2 };
struct Request { RequestKind type; std::uint64_t issue, generation, sender; };
struct Command { CommandKind type; std::uint64_t issue, generation, sender; };
struct Reply { ReplyKind type; std::uint64_t issue, generation, writer; };
struct Event { EventKind type; std::uint64_t issue, generation, writer; };
struct Device {
    Process process;
    int permit = -1;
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

void close_fd(int& fd) {
    if (fd < 0) return;
    check(::close(fd) == 0);
    fd = -1;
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

Context identity(std::uint64_t issue, std::uint64_t generation = 1) {
    return Context{1, 2, 3, generation, 5, 6, issue};
}

bool pidfd_live(int fd) {
    pollfd input{fd, POLLIN, 0};
    int ready;
    do { ready = ::poll(&input, 1, 0); } while (ready < 0 && errno == EINTR);
    check(ready >= 0);
    return ready == 0;
}

// Single-issue fixture. Its deadline is fixed by the independent parent before
// creating the issuing process. No timestamp from the stopped guest extends it.
void device_main(const fs::path& root, int permit, int control, int inspect, int events,
                 std::optional<Ms> cutoff) {
    const auto self = static_cast<std::uint64_t>(::getpid());
    std::uint64_t generation = 1;
    std::set<std::uint64_t> consumed, retired;
    bool active = false, drop_reply = false;
    std::uint64_t active_issue = 0, active_generation = 0, active_owner = 0;
    int owner_fd = -1;
    const auto close_active = [&] {
        close_fd(owner_fd);
        active = false;
        active_issue = active_generation = active_owner = 0;
    };
    const auto retire_active = [&] {
        if (!active) return;
        retired.insert(active_issue);
        close_active();
    };
    const auto handle_permit = [&] {
        if (permit < 0) return;
        const auto request = read_value<Request>(permit);
        if (!request) {
            close_fd(permit);
            return;
        }
        check(request->issue > 0 && request->generation > 0 && request->sender > 0);
        if (request->type == RequestKind::retire) {
            const bool valid = active && active_issue == request->issue && !pidfd_live(owner_fd);
            if (valid) {
                retire_active();
                send_reply(permit, Reply{ReplyKind::revoked, request->issue, generation, self});
            } else {
                send_reply(permit, Reply{ReplyKind::denied, request->issue, generation, self});
            }
            return;
        }
        if (request->type == RequestKind::register_permit) {
            const bool valid = !active && request->generation == generation &&
                               !consumed.count(request->issue) && !retired.count(request->issue);
            if (valid) {
                owner_fd = ::syscall(SYS_pidfd_open, request->sender, 0);
                check(owner_fd >= 0);
                active = true;
                active_issue = request->issue;
                active_generation = request->generation;
                active_owner = request->sender;
            }
            send_reply(permit, Reply{valid ? ReplyKind::registered : ReplyKind::denied,
                                     request->issue, generation, self});
            return;
        }
        check(request->type == RequestKind::execute);
        const bool valid = active && active_issue == request->issue &&
                           active_generation == request->generation && active_owner == request->sender &&
                           request->generation == generation && !consumed.count(request->issue) &&
                           !retired.count(request->issue) && pidfd_live(owner_fd) &&
                           (!cutoff || (control >= 0 && current_boot_ms() < *cutoff));
        if (valid) {
            write_effect(root, request->issue, active_owner);
            consumed.insert(request->issue);
            write_value(events, Event{EventKind::effect, request->issue, generation, self});
            close_active();
            if (drop_reply) {
                drop_reply = false;
            } else {
                send_reply(permit, Reply{ReplyKind::allowed, request->issue, generation, self});
            }
        } else {
            if (active && active_issue == request->issue && active_owner == request->sender)
                retire_active();
            send_reply(permit, Reply{ReplyKind::denied, request->issue, generation, self});
        }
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
            write_value(events, Event{EventKind::generation, 0, generation, self});
            send_reply(fd, Reply{ReplyKind::revoked, 0, generation, self});
            return false;
        }
        if (command->type == CommandKind::inspect_issue) {
            const auto kind = consumed.count(command->issue) ? ReplyKind::consumed
                              : retired.count(command->issue) ? ReplyKind::retired
                              : ReplyKind::current;
            send_reply(fd, Reply{kind, command->issue, generation, self});
            return false;
        }
        if (command->type == CommandKind::drop_action_reply) {
            drop_reply = true;
            send_reply(fd, Reply{ReplyKind::current, 0, generation, self});
            return false;
        }
        check(command->type == CommandKind::inspect);
        send_reply(fd, Reply{ReplyKind::current, 0, generation, self});
        return false;
    };
    for (;;) {
        pollfd fds[] = {{permit, POLLIN, 0}, {control, POLLIN, 0}, {inspect, POLLIN, 0}};
        int ready;
        do { ready = ::poll(fds, 3, -1); } while (ready < 0 && errno == EINTR);
        check(ready > 0);
        if (fds[1].revents && handle_control(control)) return;
        if (fds[0].revents) handle_permit();
        if (fds[2].revents && handle_control(inspect)) return;
    }
}

Device spawn_device(const fs::path& root, std::optional<Ms> cutoff = std::nullopt) {
    int permit[2], control[2], inspect[2], events[2];
    check(::socketpair(AF_UNIX, SOCK_STREAM, 0, permit) == 0);
    check(::socketpair(AF_UNIX, SOCK_STREAM, 0, control) == 0);
    check(::socketpair(AF_UNIX, SOCK_STREAM, 0, inspect) == 0);
    check(::socketpair(AF_UNIX, SOCK_STREAM, 0, events) == 0);
    const auto parent = ::getpid();
    const auto pid = ::fork();
    check(pid >= 0);
    if (pid == 0) {
        for (auto* pair : {permit, control, inspect, events}) ::close(pair[0]);
        try {
            guard_child(parent);
            device_main(root, permit[1], control[1], inspect[1], events[1], cutoff);
            _exit(0);
        } catch (...) {
            _exit(unexpected_error);
        }
    }
    for (auto* pair : {permit, control, inspect, events}) ::close(pair[1]);
    Device device;
    device.process.pid = pid;
    device.permit = permit[0];
    device.control = control[0];
    device.inspect = inspect[0];
    device.events = events[0];
    return device;
}

void finish_device(Device& device) {
    write_value(device.inspect, Command{CommandKind::finish, 0, 0, static_cast<std::uint64_t>(::getpid())});
    close_fd(device.permit);
    close_fd(device.control);
    close_fd(device.inspect);
    close_fd(device.events);
    echeck(exited_with(device.process.wait(), 0));
}

void expect_event(Device& device, EventKind type, std::uint64_t issue, std::uint64_t generation) {
    const auto event = read_required<Event>(device.events);
    echeck(event.type == type && event.issue == issue && event.generation == generation &&
           event.writer == static_cast<std::uint64_t>(device.process.pid));
}

void expect_reply(int fd, ReplyKind type, std::uint64_t issue, std::uint64_t generation, pid_t writer) {
    const auto reply = read_required<Reply>(fd);
    echeck(reply.type == type && reply.issue == issue && reply.generation == generation &&
           reply.writer == static_cast<std::uint64_t>(writer));
}

std::uint64_t inspect_device(Device& device) {
    write_value(device.inspect, Command{CommandKind::inspect, 0, 0, static_cast<std::uint64_t>(::getpid())});
    const auto reply = read_required<Reply>(device.inspect);
    echeck(reply.type == ReplyKind::current && reply.issue == 0 &&
           reply.writer == static_cast<std::uint64_t>(device.process.pid));
    return reply.generation;
}

void expect_issue(Device& device, std::uint64_t issue, ReplyKind expected) {
    write_value(device.inspect, Command{CommandKind::inspect_issue, issue, 0,
                                        static_cast<std::uint64_t>(::getpid())});
    const auto reply = read_required<Reply>(device.inspect);
    echeck(reply.type == expected && reply.issue == issue &&
           reply.writer == static_cast<std::uint64_t>(device.process.pid));
    echeck(reply.generation == inspect_device(device));
}

Process spawn_revoker(Device& device, std::uint64_t generation) {
    const auto parent = ::getpid();
    Process observer;
    const auto pid = ::fork();
    check(pid >= 0);
    if (pid == 0) {
        close_fd(device.permit);
        close_fd(device.inspect);
        close_fd(device.events);
        try {
            guard_child(parent);
            check(::shutdown(device.control, SHUT_RD) == 0);
            write_value(device.control, Command{CommandKind::revoke, 0, generation,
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
    persist(root / "attempts.log", O_CREAT | O_EXCL, "W54\n");
}

void expect_effect(const fs::path& root, std::uint64_t issue, pid_t requester, pid_t device) {
    const auto effects = read_effects(root);
    const auto found = std::find_if(effects.begin(), effects.end(), [&](const auto& effect) {
        return effect.issue == issue && effect.requester == static_cast<std::uint64_t>(requester) &&
               effect.writer == static_cast<std::uint64_t>(device);
    });
    echeck(found != effects.end());
    const auto name = "effect-" + std::to_string(issue) + "-" + std::to_string(device) + ".log";
    echeck(bytes(root / "effects" / name) == fields(issue, requester, device) + "\n");
}

void guest_main(const fs::path& root, int permit, int stages, pid_t device,
                const Context& id, Ms delta, bool released) {
    LocalLock lock(root);
    const auto self = static_cast<std::uint64_t>(::getpid());
    Trial trial(id, origin);
    bool valid = trial.consume(id, origin, true) &&
                 trial.receive(Frame{id, origin, 1, 0, 1}, origin) &&
                 trial.receive(Frame{id, origin, 2, 1000, 0}, origin) &&
                 trial.admit(id, origin + delta, true, true);
    if (!valid) {
        write_value(stages, Reply{ReplyKind::denied, id.issue, id.generation, self});
        return;
    }
    write_value(permit, Request{RequestKind::register_permit, id.issue, id.generation, self});
    const auto registration = read_required<Reply>(permit);
    check(registration.issue == id.issue && registration.writer == static_cast<std::uint64_t>(device));
    if (registration.type != ReplyKind::registered) {
        write_value(stages, Reply{ReplyKind::denied, id.issue, registration.generation, self});
        return;
    }
    check(registration.generation == id.generation);
    persist(root / "attempts.log", O_APPEND, fields(id.issue, id.generation, self) + "\n");
    write_value(stages, Reply{ReplyKind::attempted, id.issue, id.generation, self});
    check(::raise(SIGSTOP) == 0);
    write_value(permit, Request{RequestKind::execute, id.issue, id.generation, self});
    const auto reply = read_required<Reply>(permit);
    check(reply.issue == id.issue && reply.writer == static_cast<std::uint64_t>(device));
    if (reply.type == ReplyKind::allowed)
        valid = trial.admit(id, origin + delta, released, true);
    else
        valid = false;
    write_value(stages, Reply{valid ? ReplyKind::allowed : ReplyKind::denied,
                              id.issue, reply.generation, self});
}

Guest spawn_guest(const fs::path& root, Device& device, const Context& id, Ms delta, bool released = true) {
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
            guest_main(root, device.permit, stages[1], device.process.pid, id, delta, released);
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

pid_t run_guest(const fs::path& root, Device& device, const Context& id, Ms delta,
                ReplyKind expected, std::uint64_t current, bool released = true) {
    auto guest = spawn_guest(root, device, id, delta, released);
    const auto owner = guest.process.pid;
    const auto first = read_required<Reply>(guest.stages);
    if (first.type == ReplyKind::denied) {
        echeck(expected == ReplyKind::denied && first.issue == id.issue &&
               first.generation == current && first.writer == static_cast<std::uint64_t>(guest.process.pid));
        echeck(exited_with(guest.process.wait(), 0));
        close_fd(guest.stages);
        echeck(lock_available(root));
        return owner;
    }
    echeck(first.type == ReplyKind::attempted && first.issue == id.issue &&
           first.generation == id.generation && first.writer == static_cast<std::uint64_t>(guest.process.pid));
    expect_stopped(guest.process.pid);
    echeck(!lock_available(root));
    finish_guest(guest, expected, id.issue, current);
    echeck(lock_available(root));
    return owner;
}

void run_freshness(const fs::path& dir) {
    const auto guest = dir / "guest", device_root = dir / "device";
    initialize_guest(guest);
    check(fs::create_directories(device_root));
    auto device = spawn_device(device_root);
    run_guest(guest, device, identity(1), 350, ReplyKind::denied, 1);
    run_guest(guest, device, identity(2), 20000, ReplyKind::denied, 1);
    const auto valid = run_guest(guest, device, identity(3), 349, ReplyKind::allowed, 1);
    expect_effect(device_root, 3, valid, device.process.pid);
    run_guest(guest, device, identity(3), 349, ReplyKind::denied, 1);
    const auto no_release = run_guest(guest, device, identity(4), 349, ReplyKind::denied, 1, false);
    expect_effect(device_root, 4, no_release, device.process.pid);
    expect_issue(device, 4, ReplyKind::consumed);
    run_guest(guest, device, identity(4), 349, ReplyKind::denied, 1);
    echeck(read_effects(device_root).size() == 2);
    finish_device(device);
    std::cout << dir.filename().string() << " deadline=350-denied suspend=denied release=required\n";
}

enum class Scenario { on_time, guest_only, expired, disconnected };

void run_stopped_guest(const fs::path& dir, Scenario scenario) {
    const auto guest = dir / "guest", device_root = dir / "device";
    initialize_guest(guest);
    check(fs::create_directories(device_root));
    const auto cutoff = current_boot_ms() + 350;
    const bool guest_only = scenario == Scenario::guest_only;
    const bool delayed = guest_only || scenario == Scenario::expired;
    auto device = spawn_device(device_root, guest_only ? std::nullopt : std::optional<Ms>(cutoff));
    auto old = spawn_guest(guest, device, identity(7), 349);
    expect_stage(old, ReplyKind::attempted, 7, 1);
    expect_stopped(old.process.pid);
    echeck(read_effects(device_root).empty());
    echeck(current_boot_ms() < cutoff);  // The expiry must happen during the stop.
    if (scenario == Scenario::disconnected) {
        close_fd(device.control);
        // The control channel has priority over the inspection request.
        echeck(inspect_device(device) == 1);
    } else if (delayed) {
        const timespec until{cutoff / 1000, (cutoff % 1000) * 1000000};
        int rc;
        do { rc = ::clock_nanosleep(CLOCK_BOOTTIME, TIMER_ABSTIME, &until, nullptr); }
        while (rc == EINTR);
        echeck(rc == 0 && current_boot_ms() >= cutoff);
    }
    // Same live PID, same generation and a frozen guest age of 349 ms.
    const bool success = guest_only || scenario == Scenario::on_time;
    finish_guest(old, success ? ReplyKind::allowed : ReplyKind::denied, 7, 1);
    if (!delayed) echeck(current_boot_ms() < cutoff);
    expect_issue(device, 7, success ? ReplyKind::consumed : ReplyKind::retired);
    echeck(read_effects(device_root).size() == (success ? 1u : 0u));
    finish_device(device);
    std::cout << dir.filename().string() << " effects=" << (success ? 1 : 0) << "\n";
}

void run_recovery(const fs::path& dir) {
    const auto guest = dir / "guest", device_root = dir / "device";
    initialize_guest(guest);
    check(fs::create_directories(device_root));
    auto device = spawn_device(device_root);
    auto old = spawn_guest(guest, device, identity(7), 349);
    expect_stage(old, ReplyKind::attempted, 7, 1);
    expect_stopped(old.process.pid);
    echeck(!lock_available(guest) && read_effects(device_root).empty());
    echeck(fs::copy_file(guest / "attempts.log", dir / "saved-attempts.log"));
    auto observer = spawn_revoker(device, 2);
    expect_stopped(observer.pid);
    expect_event(device, EventKind::generation, 0, 2);
    echeck(::kill(observer.pid, SIGKILL) == 0);
    const auto status = observer.wait();
    echeck(WIFSIGNALED(status) && WTERMSIG(status) == SIGKILL);
    close_fd(device.control);
    finish_guest(old, ReplyKind::denied, 7, 2);
    echeck(lock_available(guest) && read_effects(device_root).empty());
    echeck(fs::copy_file(dir / "saved-attempts.log", guest / "attempts.log",
                         fs::copy_options::overwrite_existing));
    run_guest(guest, device, identity(7), 349, ReplyKind::denied, 2);
    run_guest(guest, device, identity(8), 349, ReplyKind::denied, 2);
    echeck(read_effects(device_root).empty());
    echeck(inspect_device(device) == 2);
    const auto fresh = run_guest(guest, device, identity(8, 2), 349, ReplyKind::allowed, 2);
    expect_effect(device_root, 8, fresh, device.process.pid);
    run_guest(guest, device, identity(8, 2), 349, ReplyKind::denied, 2);
    echeck(read_effects(device_root).size() == 1);
    finish_device(device);
    std::cout << dir.filename().string() << " rollback=denied stale=denied fresh=once\n";
}

void run_process_death(const fs::path& dir) {
    const auto guest = dir / "guest", device_root = dir / "device";
    initialize_guest(guest);
    check(fs::create_directories(device_root));
    auto device = spawn_device(device_root);
    auto old = spawn_guest(guest, device, identity(7), 349);
    expect_stage(old, ReplyKind::attempted, 7, 1);
    expect_stopped(old.process.pid);
    echeck(::kill(old.process.pid, SIGKILL) == 0);
    const auto status = old.process.wait();
    echeck(WIFSIGNALED(status) && WTERMSIG(status) == SIGKILL);
    close_fd(old.stages);
    echeck(lock_available(guest));
    run_guest(guest, device, identity(8), 349, ReplyKind::denied, 1);
    write_value(device.permit, Request{RequestKind::retire, 7, 1,
                                       static_cast<std::uint64_t>(::getpid())});
    expect_reply(device.permit, ReplyKind::revoked, 7, 1, device.process.pid);
    run_guest(guest, device, identity(7), 349, ReplyKind::denied, 1);
    const auto fresh = run_guest(guest, device, identity(8), 349, ReplyKind::allowed, 1);
    expect_effect(device_root, 8, fresh, device.process.pid);
    echeck(read_effects(device_root).size() == 1);
    finish_device(device);
    std::cout << dir.filename().string() << " dead-owner=retired fresh=once\n";
}

void run_dead_action(const fs::path& dir) {
    const auto guest = dir / "guest", device_root = dir / "device";
    initialize_guest(guest);
    check(fs::create_directories(device_root));
    auto device = spawn_device(device_root);
    auto old = spawn_guest(guest, device, identity(7), 349);
    const auto old_pid = old.process.pid;
    expect_stage(old, ReplyKind::attempted, 7, 1);
    expect_stopped(old_pid);
    echeck(::kill(old_pid, SIGKILL) == 0);
    const auto status = old.process.wait();
    echeck(WIFSIGNALED(status) && WTERMSIG(status) == SIGKILL);
    close_fd(old.stages);
    write_value(device.permit, Request{RequestKind::execute, 7, 1,
                                       static_cast<std::uint64_t>(old_pid)});
    expect_reply(device.permit, ReplyKind::denied, 7, 1, device.process.pid);
    expect_issue(device, 7, ReplyKind::retired);
    echeck(read_effects(device_root).empty());
    const auto fresh = run_guest(guest, device, identity(8), 349, ReplyKind::allowed, 1);
    expect_effect(device_root, 8, fresh, device.process.pid);
    echeck(read_effects(device_root).size() == 1);
    finish_device(device);
    std::cout << dir.filename().string() << " dead-pid=denied fresh=once\n";
}

void run_lost_action_reply(const fs::path& dir) {
    const auto guest = dir / "guest", device_root = dir / "device";
    initialize_guest(guest);
    check(fs::create_directories(device_root));
    auto device = spawn_device(device_root);
    auto old = spawn_guest(guest, device, identity(7), 349);
    const auto old_pid = old.process.pid;
    expect_stage(old, ReplyKind::attempted, 7, 1);
    expect_stopped(old.process.pid);
    write_value(device.control, Command{CommandKind::drop_action_reply, 0, 0,
                                        static_cast<std::uint64_t>(::getpid())});
    expect_reply(device.control, ReplyKind::current, 0, 1, device.process.pid);
    echeck(::kill(old.process.pid, SIGCONT) == 0);
    expect_event(device, EventKind::effect, 7, 1);
    echeck(::kill(old.process.pid, SIGKILL) == 0);
    const auto status = old.process.wait();
    echeck(WIFSIGNALED(status) && WTERMSIG(status) == SIGKILL);
    echeck(!read_value<Reply>(old.stages));
    close_fd(old.stages);
    expect_issue(device, 7, ReplyKind::consumed);
    run_guest(guest, device, identity(7), 349, ReplyKind::denied, 1);
    const auto fresh = run_guest(guest, device, identity(8), 349, ReplyKind::allowed, 1);
    expect_effect(device_root, 7, old_pid, device.process.pid);
    expect_effect(device_root, 8, fresh, device.process.pid);
    echeck(read_effects(device_root).size() == 2);
    finish_device(device);
    std::cout << dir.filename().string() << " unknown=consumed retry=denied fresh=once\n";
}
} // namespace

int main(int argc, char** argv) try {
    if (argc != 2) return 2;
    ::signal(SIGPIPE, SIG_IGN);
    alarm(60);
    const auto root = fs::path(argv[1]) /
        ("local-contract-" + std::to_string(std::chrono::steady_clock::now().time_since_epoch().count()) +
         "-" + std::to_string(::getpid()));
    check(fs::create_directories(root));
    run_freshness(root / "freshness");
    run_stopped_guest(root / "on-time", Scenario::on_time);
    run_stopped_guest(root / "guest-only", Scenario::guest_only);
    run_stopped_guest(root / "expiry-while-stopped", Scenario::expired);
    run_stopped_guest(root / "observer-loss", Scenario::disconnected);
    run_recovery(root / "recovery");
    run_process_death(root / "process-death");
    run_dead_action(root / "dead-action");
    run_lost_action_reply(root / "lost-action-reply");
    std::cout << "PASS " << checks << " local-contract checks, CPU fixture only, no live grant\n";
} catch (const std::exception& e) {
    std::cerr << e.what() << '\n';
    return 1;
}
