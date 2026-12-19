// SPDX-License-Identifier: MIT
// Offline end-to-end fixture. The witness is never part of a VM snapshot.
#include "clock_trial.hpp"

#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <map>
#include <memory>
#include <sstream>
#include <fcntl.h>
#include <unistd.h>

namespace {
namespace fs = std::filesystem;
using clock_local::Context;
using clock_local::Frame;
using clock_local::Ms;
using clock_local::Trial;
constexpr Ms origin = 100000;

enum class State { issued = 1, consumed = 2, done = 3, acked = 4, closed = 5 };

// A separate, serialized participant in this fixture. Loss of continuity is
// an external input. Local clocks and the journal cannot detect it alone.
class Witness {
    Context expected;
    bool bound = true;
    std::uint64_t latest = 0;
    State phase = State::closed;

public:
    explicit Witness(Context id) : expected(id) {}
    static bool domain(const Context& a, const Context& b) {
        return a.boot == b.boot && a.time_namespace == b.time_namespace &&
               a.session == b.session && a.generation == b.generation &&
               a.continuity == b.continuity && a.plan == b.plan;
    }
    void lose() {
        bound = false;
        phase = State::closed;
    }
    void rebind(const Context& id) {
        if (id.continuity <= expected.continuity)
            throw std::runtime_error("rebind did not advance external continuity");
        expected = id;
        bound = true;
        latest = 0;
        phase = State::closed;
    }
    bool issue(const Context& id) {
        if (!bound || !domain(expected, id) || id.issue <= latest ||
            (phase != State::closed && phase != State::acked)) return false;
        latest = id.issue;
        phase = State::issued;
        return true;
    }
    bool current(const Context& id, State required) const {
        return bound && domain(expected, id) && id.issue == latest && phase == required;
    }
    void revoke(const Context& id) {
        if (domain(expected, id) && id.issue == latest) phase = State::closed;
    }
    bool advance(const Context& id, State from, State to) {
        if (!current(id, from)) return false;
        phase = to;
        return true;
    }
};

struct Entry {
    Context id;
    Ms prepared;
    State state = State::issued;
    std::unique_ptr<Trial> trial;
};

class Coordinator {
    fs::path journal;
    const Context binding;
    Witness& witness;
    std::map<std::uint64_t, Entry> entries;
    Entry* active = nullptr;

    void save() {
        const auto temp = journal.string() + ".next";
        {
            std::ofstream out(temp, std::ios::trunc);
            if (!out) throw std::runtime_error("journal write");
            for (const auto& [key, entry] : entries) {
                const auto& id = entry.id;
                out << key << ' ' << id.boot << ' ' << id.time_namespace << ' ' << id.session << ' '
                    << id.generation << ' ' << id.continuity << ' ' << id.plan << ' ' << id.issue << ' '
                    << entry.prepared << ' ' << static_cast<int>(entry.state) << '\n';
            }
            out.flush();
            if (!out) throw std::runtime_error("journal flush");
        }
        const int fd = ::open(temp.c_str(), O_RDONLY);
        if (fd < 0) throw std::runtime_error("journal open");
        const int result = ::fsync(fd);
        if (::close(fd) != 0 || result != 0) throw std::runtime_error("journal fsync");
        fs::rename(temp, journal);
    }
    void load() {
        if (!fs::exists(journal)) return;
        std::ifstream in(journal);
        if (!in) throw std::runtime_error("journal open");
        std::string line;
        while (std::getline(in, line)) {
            std::istringstream row(line);
            std::uint64_t key;
            Entry entry;
            int state;
            if (!(row >> key >> entry.id.boot >> entry.id.time_namespace >> entry.id.session >>
                  entry.id.generation >> entry.id.continuity >> entry.id.plan >> entry.id.issue >>
                  entry.prepared >> state) || in.eof() || !row.eof() || key != entry.id.issue || !key ||
                entry.prepared <= 0 || state < static_cast<int>(State::issued) || state > static_cast<int>(State::acked) ||
                entries.count(key))
                throw std::runtime_error("invalid journal");
            entry.state = static_cast<State>(state);
            entries.emplace(key, std::move(entry));
        }
        if (!in.eof() || in.bad() || entries.empty()) throw std::runtime_error("journal read");
    }
    bool close_issue() {
        if (active) witness.revoke(active->id);
        active = nullptr;
        return false;
    }
    void persist() {
        try { save(); }
        catch (...) { close_issue(); throw; }
    }
    bool current(const Context& id, State required) {
        if (!active || active->state != required) return false;
        if (!active->id.same(id) || !witness.current(id, required)) return close_issue();
        return true;
    }
    bool advance(State next) {
        if (!witness.advance(active->id, active->state, next)) return close_issue();
        active->state = next;
        persist();
        return true;
    }

public:
    Coordinator(fs::path path, const Context& id, Witness& external)
        : journal(std::move(path)), binding(id), witness(external) {
        fs::create_directories(journal.parent_path());
        load();  // Never recover an active permission from disk.
    }
    bool issue(const Context& id, Ms now) {
        if (!Witness::domain(binding, id) || entries.count(id.issue) || now <= 0) return false;
        auto trial = std::make_unique<Trial>(id, now);
        if (!witness.issue(id)) return false;
        auto& entry = entries[id.issue];
        entry.id = id;
        entry.prepared = now;
        entry.trial = std::move(trial);
        active = &entry;
        persist();
        return true;
    }
    bool consume(const Context& id, Ms now) {
        if (!current(id, State::issued)) return false;
        if (!active->trial->consume(id, now, true)) return close_issue();
        return advance(State::consumed);
    }
    bool receive(const Frame& frame, Ms now) {
        // This one-effect experiment cannot renew a completed launch while
        // waiting for its ACK. In particular a subsequent HOLD cancels it.
        if (active && active->state == State::done) return close_issue();
        if (!current(frame.id, State::consumed)) return false;
        if (!active->trial->receive(frame, now)) return close_issue();
        return true;
    }
    bool admit(const Context& id, Ms now, bool safe) {
        if (!current(id, State::consumed)) return false;
        if (!safe) return close_issue();
        if (!active->trial->admit(id, now, safe, true)) {
            // HOLD can be followed by GRANT. Expiration spends the issue.
            if (active->trial->terminal()) return close_issue();
            return false;
        }
        return advance(State::done);
    }
    bool complete(const Context& id, Ms now, bool safe, bool released) {
        if (!current(id, State::done)) return false;
        // Recheck the original publication and the last monotonic observation.
        if (!safe || !released || !active->trial->admit(id, now, safe, true))
            return close_issue();
        return advance(State::acked);
    }
};

int e2e_checks = 0;
void echeck(bool value) {
    ++e2e_checks;
    if (!value) throw std::runtime_error("e2e case " + std::to_string(e2e_checks));
}
Context changed(Context id, int part) {
    switch (part) {
        case 0: ++id.boot; break;
        case 1: ++id.time_namespace; break;
        case 2: ++id.session; break;
        case 3: ++id.generation; break;
        case 4: ++id.continuity; break;
        case 5: ++id.plan; break;
        case 6: ++id.issue; break;
    }
    return id;
}
Context identity(std::uint64_t issue = 7) { return Context{1, 2, 3, 4, 5, 6, issue}; }
Frame grant(const Context& id, Ms prepared, Ms seq = 2) { return Frame{id, prepared, seq, 1000, 0}; }

void scenario(const fs::path& root) {
    const Context id = identity();
    Witness witness{id};
    const auto journal = root / "state.journal";
    Coordinator vm(journal, id, witness);
    echeck(vm.issue(id, origin));
    echeck(!vm.issue(id, origin));
    echeck(vm.consume(id, origin + 14999));
    echeck(!vm.consume(id, origin + 14999));
    echeck(vm.receive({id, origin + 14999, 1, 0, 1}, origin + 14999));
    echeck(!vm.admit(id, origin + 14999, true));
    echeck(vm.receive(grant(id, origin + 14999), origin + 15348));
    echeck(vm.admit(id, origin + 15348, true));
    echeck(!vm.admit(id, origin + 15348, true));
    echeck(vm.complete(id, origin + 15348, true, true));
    echeck(!vm.complete(id, origin + 15348, true, true));

    Witness expiry_gate{id};
    Coordinator expiry(root / "expiry.journal", id, expiry_gate);
    echeck(expiry.issue(id, origin));
    echeck(expiry.consume(id, origin));
    echeck(expiry.receive({id, origin, 1, 0, 1}, origin));
    echeck(!expiry.receive(grant(id, origin + 350), origin + 350));
    echeck(!expiry.admit(id, origin + 350, true));

    Witness revoked_gate{id};
    Coordinator revoked(root / "revoked.journal", id, revoked_gate);
    echeck(revoked.issue(id, origin) && revoked.consume(id, origin));
    echeck(revoked.receive({id, origin, 1, 0, 1}, origin));
    echeck(revoked.receive(grant(id, origin), origin));
    revoked_gate.revoke(id);
    echeck(!revoked.admit(id, origin, true));
    echeck(!revoked.complete(id, origin, true, true));

    for (int part = 0; part < 6; ++part) {
        const auto wrong = changed(id, part);
        Coordinator bound(root / ("binding-" + std::to_string(part) + ".journal"), id, witness);
        echeck(!bound.issue(wrong, origin));
    }
    Witness lost_gate{id};
    Coordinator lost(root / "lost.journal", id, lost_gate);
    echeck(lost.issue(id, origin) && lost.consume(id, origin));
    echeck(lost.receive({id, origin, 1, 0, 1}, origin));
    echeck(lost.receive(grant(id, origin), origin));
    lost_gate.lose();
    echeck(!lost.admit(id, origin, true));
    echeck(!lost.complete(id, origin, true, true));
    echeck(!lost.issue(identity(8), origin));
    echeck(!lost.admit(id, origin + 1, true));

    Witness late_revoke_gate{id};
    Coordinator late_revoke(root / "late-revoke.journal", id, late_revoke_gate);
    echeck(late_revoke.issue(id, origin) && late_revoke.consume(id, origin));
    echeck(late_revoke.receive({id, origin, 1, 0, 1}, origin));
    echeck(late_revoke.receive(grant(id, origin), origin));
    echeck(late_revoke.admit(id, origin, true));
    late_revoke_gate.revoke(id);
    echeck(!late_revoke.complete(id, origin, true, true));

    Witness suspended_gate{id};
    Coordinator suspended(root / "suspended.journal", id, suspended_gate);
    echeck(suspended.issue(id, origin) && suspended.consume(id, origin));
    echeck(suspended.receive({id, origin, 1, 0, 1}, origin));
    echeck(suspended.receive(grant(id, origin), origin));
    echeck(!suspended.admit(id, origin + 55000, true));
    echeck(!suspended.complete(id, origin + 55000, true, true));
}

void restart_and_rollback(const fs::path& root) {
    const auto journal = root / "vm.journal";
    const Context id = identity();
    Witness external{id};
    {
        Coordinator first(journal, id, external);
        echeck(first.issue(id, origin) && first.consume(id, origin));
        echeck(first.receive({id, origin, 1, 0, 1}, origin));
        echeck(first.receive(grant(id, origin), origin));
        echeck(first.admit(id, origin, true));
        echeck(!first.complete(id, origin + 55000, true, true));
    }
    {
        Coordinator restarted(journal, id, external);
        const auto fresh = identity(8);
        echeck(!restarted.admit(id, origin, true));
        echeck(!restarted.receive(grant(id, origin), origin));
        echeck(restarted.issue(fresh, origin + 1));
        echeck(restarted.consume(fresh, origin + 1));
        echeck(restarted.receive({fresh, origin + 1, 1, 0, 1}, origin + 1));
        echeck(restarted.receive(grant(fresh, origin + 1), origin + 1));
        echeck(restarted.admit(fresh, origin + 1, true));
        echeck(restarted.complete(fresh, origin + 1, true, true));
        echeck(!restarted.issue(fresh, origin + 1));
    }
    const auto snapshot = root / "snapshot.journal";
    fs::copy_file(journal, snapshot);
    external.lose();
    {
        Coordinator rolled(snapshot, id, external);
        echeck(!rolled.issue(identity(9), origin + 100));
        echeck(!rolled.admit(id, origin + 100, true));
        auto rebound = identity(9);
        rebound.continuity = 7;
        echeck(!rolled.issue(rebound, origin + 100));
        external.rebind(rebound);
        echeck(!rolled.issue(rebound, origin + 100));
        Coordinator renewed(snapshot, rebound, external);
        echeck(renewed.issue(rebound, origin + 100));
        echeck(renewed.consume(rebound, origin + 100));
        echeck(renewed.receive({rebound, origin + 100, 1, 0, 1}, origin + 100));
        echeck(renewed.receive(grant(rebound, origin + 100), origin + 100));
        echeck(renewed.admit(rebound, origin + 100, true));
        echeck(renewed.complete(rebound, origin + 100, true, true));
        auto backward = rebound;
        backward.continuity = 6;
        bool rejected_rebind = false;
        try { external.rebind(backward); }
        catch (const std::exception&) { rejected_rebind = true; }
        echeck(rejected_rebind);
    }
    std::ofstream corrupt(journal, std::ios::trunc);
    corrupt << "not-a-journal\n";
    corrupt.close();
    bool rejected = false;
    try { Coordinator invalid(journal, id, external); }
    catch (const std::exception&) { rejected = true; }
    echeck(rejected);
}

void arm(Coordinator& vm, const Context& id) {
    echeck(vm.issue(id, origin) && vm.consume(id, origin));
    echeck(vm.receive({id, origin, 1, 0, 1}, origin));
    echeck(vm.receive(grant(id, origin), origin));
}

void regressions(const fs::path& root) {
    const Context id = identity();
    // An ACK on the original test's boundary (grant + 350 ms) was accepted.
    for (const Ms age : {100, 349, 350}) {
        Witness external(id);
        Coordinator vm(root / std::to_string(age), id, external);
        arm(vm, id);
        echeck(vm.admit(id, origin + 349, true));
        echeck(vm.complete(id, origin + age, true, true) == (age == 349));
        echeck(!vm.complete(id, origin + 349, true, true));
    }
    for (bool after : {false, true}) {
        Witness external(id);
        Coordinator vm(root / (after ? "after" : "before"), id, external);
        arm(vm, id);
        if (after) echeck(vm.admit(id, origin, true));
        external.lose();  // Local time is frozen throughout the interruption.
        echeck(!vm.issue(identity(8), origin));
        auto fresh = changed(identity(8), 4);
        echeck(!vm.issue(fresh, origin));
        external.rebind(fresh);
        echeck(!vm.issue(fresh, origin));
        echeck(!vm.admit(id, origin, true));
        echeck(!vm.complete(id, origin, true, true));
        Coordinator renewed(root / (after ? "after" : "before"), fresh, external);
        arm(renewed, fresh);
        echeck(renewed.admit(fresh, origin + 1, true));
        echeck(renewed.complete(fresh, origin + 2, true, true));
    }
    for (int fault = 0; fault < 5; ++fault) {
        Witness external(id);
        Coordinator vm(root / ("fault-" + std::to_string(fault)), id, external);
        arm(vm, id);
        if (fault == 0) {
            echeck(!vm.admit(id, origin, false));
            echeck(!vm.admit(id, origin + 1, true));
            continue;
        }
        echeck(vm.admit(id, origin, true));
        if (fault == 1) echeck(!vm.receive({id, origin + 1, 3, 0, 1}, origin + 1));
        if (fault == 2) external.lose();
        echeck(!vm.complete(id, origin + 1, fault != 3, fault != 4));
        echeck(!vm.complete(id, origin + 2, true, true));
    }
    // A snapshot predating issue 7 has no local record of it. The external
    // participant has already spent that number, even with no clock change.
    Witness external(id);
    Coordinator original(root / "live", id, external);
    arm(original, id);
    echeck(original.admit(id, origin, true));
    echeck(original.complete(id, origin, true, true));
    Coordinator old(root / "old", id, external);
    echeck(!old.issue(id, origin));
    echeck(!old.issue(identity(6), origin));

    Witness timer(id);
    Coordinator expired(root / "timeout", id, timer);
    arm(expired, id);
    echeck(!expired.admit(id, origin + 350, true));
    echeck(!expired.issue(id, origin + 351));
    echeck(expired.issue(identity(8), origin + 351));

    // The restarted process must wait for independent retirement of the
    // interrupted attempt. Reopening its journal cannot retire it.
    Witness supervisor(id);
    {
        Coordinator interrupted(root / "interrupted", id, supervisor);
        arm(interrupted, id);
    }
    Coordinator fresh(root / "interrupted", id, supervisor);
    echeck(!fresh.admit(id, origin, true));
    echeck(!fresh.issue(identity(8), origin + 1));
    supervisor.revoke(id);
    echeck(!fresh.issue(id, origin + 2));
    echeck(fresh.issue(identity(8), origin + 2));

    // Storage failure must prevent a later continuation from memory.
    const auto broken = root / "broken";
    Coordinator io(broken, identity(8), external);
    arm(io, identity(8));
    fs::create_directory(broken.string() + ".next");
    bool failed = false;
    try { io.admit(identity(8), origin, true); }
    catch (const std::runtime_error&) { failed = true; }
    echeck(failed);
    echeck(!io.complete(identity(8), origin, true, true));
}
} // namespace

int main(int argc, char** argv) {
    if (argc != 2) throw std::runtime_error("usage: e2e BUILD_DIR");
    std::string pattern = (fs::path(argv[1]) / "clock-local-e2e-XXXXXX").string();
    if (!::mkdtemp(pattern.data())) throw std::runtime_error("create test directory");
    const fs::path root(pattern);
    scenario(root / "scenarios");
    restart_and_rollback(root / "recovery");
    regressions(root / "regressions");
    fs::remove_all(root);
    std::cout << "PASS " << e2e_checks << " end-to-end checks, no live admission\n";
    return 0;
}
