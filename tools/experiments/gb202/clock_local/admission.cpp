// SPDX-License-Identifier: MIT
// Linux-only offline candidate. No CUDA, production grant or host clock change.
#include "neuro/inference_gate.hpp"

#include <cstdint>
#include <fcntl.h>
#include <iostream>
#include <limits>
#include <poll.h>
#include <stdexcept>
#include <string>
#include <sys/syscall.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

namespace {
using neuro::host::Heartbeat;
using Ms = std::int64_t;

Ms boot_ms() {
    timespec ts{};
    if (clock_gettime(CLOCK_BOOTTIME, &ts)) throw std::runtime_error("CLOCK_BOOTTIME");
    return ts.tv_sec * 1000 + ts.tv_nsec / 1000000;
}

// Opaque identities below stand for already validated values. In particular,
// continuity must come from outside a restorable VM. No fields are derived
// from wall time. This is a local typed fixture, not a wire format.
struct Context {
    std::uint64_t boot, time_namespace, session, generation, continuity, plan, issue;
    bool same(const Context& b) const {
        return boot == b.boot && time_namespace == b.time_namespace && session == b.session &&
               generation == b.generation && continuity == b.continuity && plan == b.plan &&
               issue == b.issue;
    }
};
struct Frame {
    Context id;
    Ms prepared, seq;
    int duty, trim;
};

class Trial {
    const Context bound;
    const Ms issued;
    Ms last, stamp = 0, seq = 0;
    bool consumed = false, revoked = false;
    Heartbeat timer;
    std::string line;

    bool fail() {
        revoked = true;
        return false;
    }
    bool advance(Ms now) {
        // Bound the entire trial from local issue. Even a fresh publication
        // cannot bridge a gap in observation or restart the hard deadline.
        if (revoked || now < last || now - issued >= 55000 ||
            (consumed && (seq ? now >= timer.expiry_ms() : now - stamp >= 350)))
            return fail();
        last = now;
        return true;
    }

public:
    Trial(Context id, Ms now) : bound(id), issued(now), last(now) {
        if (now <= 0 || now > std::numeric_limits<Ms>::max() - 55350 ||
            !id.boot || !id.time_namespace || !id.session || !id.generation ||
            !id.continuity || !id.plan || !id.issue) throw std::invalid_argument("missing binding");
    }
    Trial(const Trial&) = delete;
    Trial& operator=(const Trial&) = delete;
    // Local issue time precedes the round trip. A peer timestamp cannot
    // extend the deadline. The caller represents a single serialized owner.
    bool consume(Context response, Ms now, bool witnessed) {
        if (!advance(now) || consumed || !witnessed || !bound.same(response) ||
            now - issued >= 15000) return fail();
        stamp = now;
        consumed = true;
        return true;
    }
    bool receive(const Frame& f, Ms now) {
        if (!advance(now) || !consumed || !bound.same(f.id) || f.prepared < issued ||
            f.prepared < stamp || f.prepared > now || f.seq <= 0 || f.seq - 1 != seq ||
            (!seq && (f.duty != 0 || f.trim != 1))) return fail();
        // Exercise the existing parser and its exact 350 ms lifetime. This
        // string stays inside the test. Never feed boot stamps to a NIF1 peer.
        line = "NIF1 " + std::to_string(f.prepared) + " " + std::to_string(f.seq) + " " +
               std::to_string(f.duty) + " " + std::to_string(f.trim) + "\n";
        if (timer.accept(line, now, now).permille < 0) return fail();
        seq = f.seq;
        stamp = f.prepared;
        return true;
    }
    // Called at the last possible point, after preparation, not at read time.
    // The independently verified site state and external witness are inputs.
    bool admit(Context actual, Ms now, bool safe, bool witnessed) {
        if (!advance(now) || !consumed || !bound.same(actual) || !safe || !witnessed)
            return fail();
        const auto grant = timer.accept(line, now, now);
        if (grant.permille < 0) return fail();
        return grant.permille > 0;
    }
};

int checks;
void check(bool value) {
    ++checks;
    if (!value) throw std::runtime_error("case " + std::to_string(checks));
}
constexpr Context id{1, 2, 3, 4, 5, 6, 7};
constexpr Ms origin = 100000;
void start(Trial& t) {
    check(t.consume(id, origin, true));
    check(t.receive({id, origin, 1, 0, 1}, origin));
    check(!t.admit(id, origin, true, true));
}

void boundaries() {
    Trial delayed(id, origin);
    check(!delayed.consume(id, origin + 15000, true));
    Trial early(id, origin);
    check(early.consume(id, origin + 14999, true));
    check(!early.consume(id, origin + 14999, true));
    Trial precomputed(id, origin);
    check(precomputed.consume(id, origin + 1, true));
    check(!precomputed.receive({id, origin, 1, 0, 1}, origin + 1));
    Trial unobserved(id, origin);
    check(!unobserved.consume(id, origin, false));
    Trial unarmed(id, origin);
    check(unarmed.consume(id, origin, true));
    check(!unarmed.receive({id, origin + 350, 1, 0, 1}, origin + 350));
    Trial no_hold(id, origin);
    check(no_hold.consume(id, origin, true));
    check(!no_hold.receive({id, origin, 1, 1000, 0}, origin));
    for (auto part : {&Context::boot, &Context::time_namespace, &Context::session,
                      &Context::generation, &Context::continuity, &Context::plan, &Context::issue}) {
        auto wrong = id;
        ++(wrong.*part);
        Trial receipt(id, origin);
        check(!receipt.consume(wrong, origin, true));
        Trial t(id, origin);
        start(t);
        check(!t.receive({wrong, origin, 2, 1000, 0}, origin));
        Trial active(id, origin);
        start(active);
        check(active.receive({id, origin, 2, 1000, 0}, origin));
        check(!active.admit(wrong, origin, true, true));
        check(!active.admit(id, origin, true, true));
    }
    for (const Frame& bad : {Frame{id, origin, 1, 1000, 0}, Frame{id, origin, 3, 1000, 0},
                             Frame{id, origin + 1, 2, 1000, 0}, Frame{id, origin, 2, 1001, 0},
                             Frame{id, origin, 2, 1000, 1}, Frame{id, origin - 1, 2, 1000, 0}}) {
        Trial t(id, origin);
        start(t);
        check(!t.receive(bad, origin));
        check(!t.receive({id, origin, 2, 1000, 0}, origin));
    }
    Trial late(id, origin);
    start(late);
    check(!late.receive({id, origin, 2, 1000, 0}, origin + 350));
    Trial t(id, origin);
    start(t);
    check(t.receive({id, origin, 2, 1000, 0}, origin + 349));
    check(t.admit(id, origin + 349, true, true));
    check(!t.admit(id, origin + 350, true, true));
    for (Ms delta : {349, 350, 20000}) {
        Trial bridge(id, origin);
        start(bridge);
        check(bridge.receive({id, origin, 2, 1000, 0}, origin));
        check(bridge.receive({id, origin + delta, 3, 1000, 0}, origin + delta) == (delta < 350));
        check(bridge.admit(id, origin + delta, true, true) == (delta < 350));
    }
    Trial hard(id, origin);
    start(hard);
    for (Ms n = 1; n < 220; ++n) {
        const Ms now = origin + n * 250;
        check(hard.receive({id, now, n + 1, 1000, 0}, now));
    }
    check(hard.admit(id, origin + 54999, true, true));
    check(!hard.admit(id, origin + 55000, true, true));
    check(!hard.receive({id, origin + 55000, 221, 1000, 0}, origin + 55000));
    for (int loss = 0; loss < 5; ++loss) {
        Trial valid(id, origin);
        start(valid);
        check(valid.receive({id, origin, 2, 1000, 0}, origin));
        if (loss == 0) check(!valid.admit(id, origin + 20000, true, true)); // suspend
        if (loss == 1) check(!valid.admit(id, origin - 1, true, true));
        if (loss == 2) check(!valid.admit(id, origin, false, true)); // demand or unsafe telemetry
        if (loss == 3) check(!valid.admit(id, origin, true, false));
        if (loss == 4) {
            check(valid.receive({id, origin, 3, 0, 1}, origin));
            check(!valid.admit(id, origin, true, true));
        }
    }
    Trial revoke(id, origin);
    start(revoke);
    check(revoke.receive({id, origin, 2, 1000, 0}, origin));
    check(revoke.admit(id, origin, true, true));
    check(revoke.receive({id, origin + 2, 3, 0, 1}, origin + 2));
    check(!revoke.admit(id, origin + 3, true, true));
    check(revoke.receive({id, origin + 4, 4, 1000, 0}, origin + 4));
    check(revoke.admit(id, origin + 5, true, true));
    check(!revoke.receive({id, origin + 1, 5, 1000, 0}, origin + 6));
    check(!revoke.admit(id, origin + 7, true, true));
    // A brand new NIF1 record delayed for 400 ms can look only 200 ms old
    // after a 200 ms wall rollback. This concerns the freshness predicate.
    Heartbeat old;
    check(old.accept("NIF1 100000 2 1000 0\n", 100200, 100400).permille == 1000);
    Heartbeat local_age;
    check(local_age.accept("NIF1 100000 2 1000 0\n", 100400, 100400).permille < 0);
    Trial stale(id, origin);
    start(stale);
    check(!stale.receive({id, origin, 2, 1000, 0}, origin + 400));
    for (Ms wall_shift : {-3600000, 3600000}) {
        Heartbeat wall;
        check(wall.accept("NIF1 4000000 2 1000 0\n", 4000010 + wall_shift, origin + 10).permille < 0);
        Trial local(id, origin);
        start(local);
        check(local.receive({id, origin, 2, 1000, 0}, origin + 10));
        check(local.admit(id, origin + 10, true, true));
    }
}

// Real local descriptors. A duplicate writer deliberately suppresses EOF.
// The process handle must still revoke the outstanding grant.
bool live(int reader, int owner) {
    pollfd fds[]{{reader, POLLIN, 0}, {owner, POLLIN, 0}};
    return poll(fds, 2, 0) == 0; // also defer if a later record is queued
}

void owner_exit() {
    int data[2], stop[2];
    check(pipe2(data, O_CLOEXEC) == 0 && pipe2(stop, O_CLOEXEC) == 0);
    const auto now = boot_ms();
    Trial trial(id, now);
    check(trial.consume(id, now, true));
    const pid_t child = fork();
    if (!child) {
        close(data[0]);
        close(stop[1]);
        const Frame frames[]{{id, boot_ms(), 1, 0, 1}, {id, boot_ms(), 2, 1000, 0}};
        char byte;
        _exit(write(data[1], frames, sizeof frames) == sizeof frames &&
              read(stop[0], &byte, 1) == 1 ? 0 : 1);
    }
    check(child > 0);
    close(stop[0]);
    const int owner = syscall(SYS_pidfd_open, child, 0);
    check(owner >= 0);
    Frame f{};
    for (int n = 0; n < 2; ++n) {
        check(read(data[0], &f, sizeof f) == sizeof f);
        check(trial.receive(f, boot_ms()));
        if (!n) check(!live(data[0], owner));
    }
    check(trial.admit(id, boot_ms(), true, live(data[0], owner)));
    check(write(stop[1], "x", 1) == 1);
    int status;
    check(waitpid(child, &status, 0) == child && WIFEXITED(status) && WEXITSTATUS(status) == 0);
    check(!live(data[0], owner));
    check(!trial.admit(id, boot_ms(), true, live(data[0], owner)));
    close(data[1]);
    close(data[0]);
    close(stop[1]);
    close(owner);
}
} // namespace

int main() {
    boundaries();
    owner_exit();
    std::cout << "PASS " << checks << " local checks, no live admission\n";
}
